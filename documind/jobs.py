"""Ingestion job and queue dispatch.

With REDIS_URL set, ingestion runs on an RQ worker (`python -m documind.worker`), so uploads return immediately and
the API stays responsive. Without Redis it falls back to FastAPI background tasks in the API process.
"""
import logging
import time
from pathlib import Path

from documind import obs, webhooks
from documind.config import get_settings
from documind.db import Document, get_sessionmaker
from documind.embeddings import get_embedder
from documind.ingest import chunk_pages, extract_pages
from documind.kv import make_redis
from documind.vectorstore import get_vectorstore

log = logging.getLogger("documind.jobs")
QUEUE_NAME = "documind"


def ingest_document(doc_id: str, owner_id: int, path: str, filename: str) -> None:
    """extract -> chunk -> embed -> store, then notify. Always leaves the document `ready` or `failed`.

    Atomicity: vectors are written before the status row is committed; if anything fails afterwards the
    vectors are removed again, so a `failed` document never leaves searchable chunks behind.
    """
    s, started = get_settings(), time.perf_counter()
    db = get_sessionmaker()()
    try:
        doc = db.get(Document, doc_id)
        if doc is None:  # deleted before the job ran
            return
        try:
            pages = extract_pages(Path(path), ocr=s.ocr_enabled, ocr_lang=s.ocr_lang,
                                  ocr_max_pages=s.ocr_max_pages, max_pages=s.max_pdf_pages,
                                  max_chars=s.max_document_chars)
            if not pages:
                raise ValueError("no extractable text (scanned PDF and OCR is disabled or unavailable)")
            chunks = chunk_pages(pages, s.chunk_size, s.chunk_overlap)
            vectors = get_embedder().embed([c.text for c in chunks])
            store = get_vectorstore()
            store.add(owner_id, doc_id, filename, chunks, vectors)
            try:
                doc.pages, doc.chunks, doc.status, doc.error = len(pages), len(chunks), "ready", None
                db.commit()
            except Exception:
                db.rollback()
                store.delete_document(owner_id, doc_id)  # compensate: no orphaned vectors
                raise
        except Exception as exc:
            log.exception("ingestion failed", extra={"fields": {"doc_id": doc_id}})
            db.rollback()
            doc = db.get(Document, doc_id)
            if doc is not None:
                doc.status, doc.error = "failed", str(exc)[:1000]
                db.commit()
        status = doc.status if doc is not None else "failed"
        obs.INGEST_TOTAL.labels(status).inc()
        obs.INGEST_SECONDS.observe(time.perf_counter() - started)
        if doc is not None and doc.callback_url:
            webhooks.deliver(doc.callback_url, "document.processed", {
                "id": doc.id, "filename": doc.filename, "status": doc.status,
                "pages": doc.pages, "chunks": doc.chunks, "error": doc.error})
    finally:
        db.close()


def enqueue(doc_id: str, owner_id: int, path: str, filename: str) -> bool:
    """Put the job on the RQ queue. Returns False when Redis is not configured (caller runs it in-process)."""
    conn = make_redis(decode_responses=False)
    if conn is None:
        return False
    from rq import Queue, Retry
    queue = Queue(QUEUE_NAME, connection=conn, is_async=not get_settings().queue_sync)
    queue.enqueue(ingest_document, doc_id, owner_id, path, filename,
                  job_timeout=900, result_ttl=0, failure_ttl=86400,
                  retry=Retry(max=2, interval=[30, 120]))  # retries cover worker crashes; handled errors mark `failed`
    return True
