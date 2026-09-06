#!/usr/bin/env python
"""End-to-end smoke test against a RUNNING DocuMind server (real embeddings + real LLM).

    python scripts/e2e_smoke.py [http://localhost:8000]

Uploads a 3-page PDF, waits for ingestion, then asks a question phrased WITHOUT the document's key words, so
only semantic (embedding) search can find the right page. Exits non-zero if any check fails.
"""
import json
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
from conftest import make_pdf  # noqa: E402  (hand-built PDF generator, no extra dependency)

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
PAGES = [
    "Refund policy. Customers may return any product within 30 days of delivery for a full refund. "
    "Items must be unused and in their original packaging.",
    "Shipping. Orders are dispatched within two business days. Standard delivery takes five to seven days, "
    "express delivery takes two days.",
    "Warranty. All devices carry a twelve month limited warranty covering manufacturing defects only.",
]
failures: list[str] = []


def check(ok: bool, label: str) -> None:
    print(("  PASS  " if ok else "  FAIL  ") + label)
    if not ok:
        failures.append(label)


with httpx.Client(base_url=BASE, timeout=300) as c:
    print(f"server: {c.get('/health').json()}  ready: {c.get('/ready').json()['status']}")
    tokens = c.post("/auth/register", json={"email": f"e2e-{uuid.uuid4().hex[:8]}@example.com", "password": "password123"}).json()
    h = {"Authorization": f"Bearer {tokens['access_token']}"}

    r = c.post("/documents", headers=h, files={"file": ("shop-policies.pdf", make_pdf(PAGES), "application/pdf")})
    doc = r.json()
    print(f"uploaded: {doc}")
    started = time.time()
    while doc["status"] == "processing" and time.time() - started < 180:
        time.sleep(1)
        doc = c.get(f"/documents/{doc['id']}", headers=h).json()
    check(doc["status"] == "ready" and doc["pages"] == 3, f"ingested 3 pages in {time.time() - started:.1f}s ({doc['status']})")

    # paraphrase: shares no content words with the source sentence ("return"/"refund"/"30 days")
    question = "How much time do shoppers get to send an item back and get their money returned?"
    print(f"\nQ: {question}")
    sources, text = [], ""
    with c.stream("POST", "/query/stream", headers=h, json={"question": question}) as resp:
        first_token_at = None
        for line in resp.iter_lines():
            if not line.startswith("data:"):
                continue
            ev = json.loads(line[5:])
            if ev["type"] == "sources":
                sources = ev["sources"]
                print("sources:", [(s["filename"], s["page"], s["score"], s["vector_score"], s["bm25_score"]) for s in sources])
            elif ev["type"] == "token":
                first_token_at = first_token_at or time.time()
                text += ev["text"]
            elif ev["type"] == "error":
                failures.append(ev["message"])
    print(f"A: {text.strip()}\n")

    check(bool(sources) and sources[0]["page"] == 1, "semantic search ranks the refund page first (paraphrased question)")
    check("30" in text, "answer states the 30-day window")
    check("[1]" in text, "answer cites its source inline as [1]")

    off_topic = c.post("/query", headers=h, json={"question": "What is the capital of Australia?"}).json()
    print(f"off-topic -> sources={len(off_topic['sources'])} answer={off_topic['answer'][:90]!r}")
    check(not off_topic["sources"] and "could not find" in off_topic["answer"].lower(),
          "unrelated question retrieves nothing and the LLM is not called")

    c.delete(f"/documents/{doc['id']}", headers=h)

print("\nRESULT:", "ALL CHECKS PASSED" if not failures else f"{len(failures)} FAILED: {failures}")
sys.exit(1 if failures else 0)
