"""Retrieval + grounded answering. Yields structured events so the API can stream them as SSE or collect them."""
import hashlib
import json
from collections.abc import Iterator

from documind import obs, retrieval
from documind.config import get_settings
from documind.embeddings import get_embedder
from documind.kv import get_kv
from documind.llm import SYSTEM_PROMPT, build_user_prompt, get_llm
from documind.vectorstore import Hit, VectorStore

NO_ANSWER = "I could not find an answer to that in your documents."


def retrieve(owner_id: int, question: str, doc_ids: list[str] | None = None, top_k: int | None = None) -> list[Hit]:
    s = get_settings()
    q_vec = get_embedder().embed([question])[0]
    hits = retrieval.search(owner_id, question, q_vec, top_k or s.top_k, doc_ids)
    obs.RETRIEVAL_HITS.observe(len(hits))
    return hits


def citation(i: int, h: Hit) -> dict:
    snippet = h.text if len(h.text) <= 300 else h.text[:297] + "..."
    return {"id": i, "doc_id": h.doc_id, "filename": h.filename, "page": h.page, "score": round(h.score, 4),
            "vector_score": None if h.vector_score is None else round(h.vector_score, 4),
            "bm25_score": None if h.bm25_score is None else round(h.bm25_score, 4), "snippet": snippet}


def answer_events(owner_id: int, question: str, doc_ids: list[str] | None = None) -> Iterator[dict]:
    """Yields: {'type': 'sources', ...} once, then {'type': 'token', ...} repeatedly, then {'type': 'done'}."""
    hits = retrieve(owner_id, question, doc_ids)
    yield {"type": "sources", "sources": [citation(i, h) for i, h in enumerate(hits, 1)]}
    if not hits:
        yield {"type": "token", "text": NO_ANSWER}
        yield {"type": "done"}
        return
    try:
        for token in get_llm().stream(SYSTEM_PROMPT, build_user_prompt(question, hits)):
            yield {"type": "token", "text": token}
    except Exception as exc:  # surface provider failures to the client instead of a dropped stream
        obs.LLM_ERRORS.inc()
        yield {"type": "error", "message": f"LLM provider error: {type(exc).__name__}"}
    yield {"type": "done"}


def _cache_key(owner_id: int, question: str, doc_ids: list[str] | None) -> str:
    s = get_settings()
    # The corpus version is part of the key, so uploading or deleting a document invalidates cached answers.
    raw = json.dumps([owner_id, " ".join(question.lower().split()), sorted(doc_ids or []),
                      VectorStore.corpus_version(owner_id), s.embedding_provider, s.embedding_model,
                      s.llm_provider, s.llm_model, s.top_k, s.min_score, s.hybrid,
                      s.reranker, s.rerank_model])
    return "ans:" + hashlib.sha256(raw.encode()).hexdigest()


def answer(owner_id: int, question: str, doc_ids: list[str] | None = None) -> dict:
    s = get_settings()
    kv, key = get_kv(), _cache_key(owner_id, question, doc_ids)
    if s.cache_ttl > 0:
        cached = kv.get(key)
        if cached:
            obs.ANSWER_CACHE.labels("hit").inc()
            return {**json.loads(cached), "cached": True}
        obs.ANSWER_CACHE.labels("miss").inc()

    sources: list[dict] = []
    parts: list[str] = []
    error = None
    for ev in answer_events(owner_id, question, doc_ids):
        if ev["type"] == "sources":
            sources = ev["sources"]
        elif ev["type"] == "token":
            parts.append(ev["text"])
        elif ev["type"] == "error":
            error = ev["message"]
    result = {"answer": "".join(parts), "sources": sources}
    if error:
        return {**result, "error": error, "cached": False}   # never cache failures
    if s.cache_ttl > 0 and sources:                          # "no answer" results are cheap and may change soon
        kv.set(key, json.dumps(result), ttl=s.cache_ttl)
    return {**result, "cached": False}
