"""Hybrid retrieval: dense vector search + BM25 lexical search, fused with Reciprocal Rank Fusion (RRF),
optionally re-scored by a cross-encoder. Dense search catches paraphrases; BM25 catches exact terms
(names, IDs, clause numbers) that embeddings blur."""
import logging
import math
import re
import threading
from collections import Counter, defaultdict
from functools import lru_cache

from documind.config import get_settings
from documind.vectorstore import Hit, get_vectorstore

log = logging.getLogger("documind.retrieval")

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = frozenset("""a an and are as at be by for from has have how i in is it its of on or that the this to was were
what when where which who why will with you your do does did can could should would about into than then there their
they we our not no yes if so but""".split())
RRF_K = 60


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


class BM25:
    """Okapi BM25 over an inverted index (only documents containing a query term are scored)."""

    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.n = len(docs)
        self.lengths = [len(d) for d in docs]
        self.avg = (sum(self.lengths) / self.n) if self.n else 0.0
        self.postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for i, doc in enumerate(docs):
            for term, tf in Counter(doc).items():
                self.postings[term].append((i, tf))

    def search(self, query: list[str], limit: int) -> list[tuple[int, float]]:
        scores: dict[int, float] = defaultdict(float)
        matched_terms: dict[int, int] = defaultdict(int)
        unique_terms = set(query)
        # A single common word (e.g. "long") should not pull an unrelated passage into
        # the hybrid ranking. Still allow one-term searches and exact identifiers.
        min_matches = min(2, len(unique_terms))
        for term in unique_terms:
            posting = self.postings.get(term)
            if not posting:
                continue
            idf = math.log(1 + (self.n - len(posting) + 0.5) / (len(posting) + 0.5))
            for i, tf in posting:
                matched_terms[i] += 1
                norm = self.k1 * (1 - self.b + self.b * self.lengths[i] / (self.avg or 1.0))
                scores[i] += idf * tf * (self.k1 + 1) / (tf + norm)
        return sorted(
            ((i, score) for i, score in scores.items() if matched_terms[i] >= min_matches),
            key=lambda kv: kv[1], reverse=True,
        )[:limit]


# One BM25 index per owner, rebuilt when the shared corpus version changes (works across replicas via the KV).
_cache: dict[int, tuple[str, BM25, list[Hit]]] = {}
_lock = threading.Lock()


def _index_for(owner_id: int) -> tuple[BM25, list[Hit]]:
    store = get_vectorstore()
    version = store.corpus_version(owner_id)
    with _lock:
        cached = _cache.get(owner_id)
        if cached and cached[0] == version:
            return cached[1], cached[2]
    chunks = store.corpus(owner_id)
    index = BM25([tokenize(c.text) for c in chunks])
    with _lock:
        _cache[owner_id] = (version, index, chunks)
    return index, chunks


def lexical_search(owner_id: int, question: str, limit: int, doc_ids: list[str] | None = None) -> list[Hit]:
    index, chunks = _index_for(owner_id)
    allowed = set(doc_ids) if doc_ids else None
    out: list[Hit] = []
    for i, score in index.search(tokenize(question), limit=len(chunks)):
        c = chunks[i]
        if allowed is not None and c.doc_id not in allowed:
            continue
        out.append(Hit(c.doc_id, c.filename, c.page, c.chunk_index, c.text, score=0.0, bm25_score=score))
        if len(out) >= limit:
            break
    return out


def _key(h: Hit) -> tuple[str, int]:
    return h.doc_id, h.chunk_index


def fuse(vector_hits: list[Hit], lexical_hits: list[Hit], min_vector_score: float) -> list[Hit]:
    """RRF over the two rankings. A chunk is kept if it is semantically close enough OR matched lexically."""
    merged: dict[tuple[str, int], Hit] = {}
    rrf: dict[tuple[str, int], float] = defaultdict(float)
    for rank, h in enumerate(vector_hits, 1):
        merged[_key(h)] = h
        rrf[_key(h)] += 1.0 / (RRF_K + rank)
    for rank, h in enumerate(lexical_hits, 1):
        k = _key(h)
        if k in merged:
            merged[k].bm25_score = h.bm25_score
        else:
            merged[k] = h
        rrf[k] += 1.0 / (RRF_K + rank)

    best = 2.0 / (RRF_K + 1)  # a chunk ranked first by both retrievers
    kept: list[Hit] = []
    for k, h in merged.items():
        semantic_ok = h.vector_score is not None and h.vector_score >= min_vector_score
        if not (semantic_ok or h.bm25_score):
            continue
        h.score = rrf[k] / best
        kept.append(h)
    kept.sort(key=lambda h: h.score, reverse=True)
    return kept


# ---------- optional reranking ----------
@lru_cache
def _load_cross_encoder(model_name: str):
    try:
        from sentence_transformers import CrossEncoder
    except ImportError as exc:
        raise RuntimeError("RERANKER=cross-encoder needs `pip install -r requirements-rerank.txt`") from exc
    return CrossEncoder(model_name)


def _sigmoid(value: float) -> float:
    """Numerically stable sigmoid for cross-encoder logits, including very large magnitudes."""
    if value >= 0:
        exp_value = math.exp(-value)
        return 1.0 / (1.0 + exp_value)
    exp_value = math.exp(value)
    return exp_value / (1.0 + exp_value)


def rerank(question: str, hits: list[Hit]) -> list[Hit]:
    """Re-score candidates with a cross-encoder, which reads question and passage together."""
    if len(hits) < 2:
        return hits
    model = _load_cross_encoder(get_settings().rerank_model)
    logits = model.predict([(question, h.text) for h in hits])
    for h, logit in zip(hits, logits):
        h.score = _sigmoid(float(logit))
    return sorted(hits, key=lambda h: h.score, reverse=True)


def search(owner_id: int, question: str, query_vector: list[float], k: int, doc_ids: list[str] | None = None) -> list[Hit]:
    s = get_settings()
    candidates = max(k * 4, 20) if (s.hybrid or s.reranker != "none") else k
    vector_hits = get_vectorstore().query(owner_id, query_vector, candidates, doc_ids)
    if s.hybrid:
        hits = fuse(vector_hits, lexical_search(owner_id, question, candidates, doc_ids), s.min_score)
    else:
        hits = [h for h in vector_hits if h.vector_score is not None and h.vector_score >= s.min_score]
    if s.reranker == "cross-encoder" and hits:
        try:
            hits = rerank(question, hits[:candidates])
        except Exception as exc:  # reranking is an enhancement: never fail the query because of it
            log.warning("rerank failed, using fused order: %s", exc)
    return hits[:k]
