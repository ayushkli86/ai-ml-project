"""Vector DB wrapper (ChromaDB). Embedded on disk by default; set CHROMA_HOST to use a Chroma server, which
lets several API replicas and the worker share one index. Every query is scoped to the owning user."""
from dataclasses import dataclass
from functools import lru_cache

import chromadb

from documind.config import get_settings
from documind.ingest import Chunk
from documind.kv import get_kv


@dataclass
class Hit:
    doc_id: str
    filename: str
    page: int
    chunk_index: int
    text: str
    score: float                       # final relevance used for ordering/display (0..1-ish, higher is better)
    vector_score: float | None = None  # cosine similarity, if the chunk came from vector search
    bm25_score: float | None = None    # raw BM25, if the chunk matched lexically


class VectorStore:
    def __init__(self, client) -> None:
        self.client = client
        self.col = client.get_or_create_collection("documind", metadata={"hnsw:space": "cosine"})

    # ---- corpus versioning: lets other processes' BM25 caches notice that this owner's data changed
    @staticmethod
    def corpus_version(owner_id: int) -> str:
        return get_kv().get(f"corpus:{owner_id}") or "0"

    @staticmethod
    def _bump(owner_id: int) -> None:
        get_kv().incr(f"corpus:{owner_id}")

    def add(self, owner_id: int, doc_id: str, filename: str, chunks: list[Chunk], embeddings: list[list[float]]) -> None:
        if not chunks:
            return
        self.col.add(
            ids=[f"{doc_id}:{c.index}" for c in chunks],
            embeddings=embeddings,
            documents=[c.text for c in chunks],
            metadatas=[{"owner_id": owner_id, "doc_id": doc_id, "filename": filename,
                        "page": c.page, "chunk_index": c.index} for c in chunks],
        )
        self._bump(owner_id)

    def query(self, owner_id: int, embedding: list[float], k: int, doc_ids: list[str] | None = None) -> list[Hit]:
        where: dict = {"owner_id": owner_id}
        if doc_ids:
            where = {"$and": [{"owner_id": owner_id}, {"doc_id": {"$in": doc_ids}}]}
        res = self.col.query(query_embeddings=[embedding], n_results=k, where=where,
                             include=["documents", "metadatas", "distances"])
        hits: list[Hit] = []
        for text, meta, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0]):
            sim = 1.0 - dist
            hits.append(Hit(doc_id=meta["doc_id"], filename=meta["filename"], page=meta["page"],
                            chunk_index=meta["chunk_index"], text=text, score=sim, vector_score=sim))
        return hits

    def corpus(self, owner_id: int) -> list[Hit]:
        """All of one user's chunks (for the lexical index). Scores are unset."""
        res = self.col.get(where={"owner_id": owner_id}, include=["documents", "metadatas"])
        return [Hit(doc_id=m["doc_id"], filename=m["filename"], page=m["page"], chunk_index=m["chunk_index"],
                    text=t, score=0.0) for t, m in zip(res["documents"], res["metadatas"])]

    def delete_document(self, owner_id: int, doc_id: str) -> None:
        self.col.delete(where={"$and": [{"owner_id": owner_id}, {"doc_id": doc_id}]})
        self._bump(owner_id)


@lru_cache
def get_vectorstore() -> VectorStore:
    s = get_settings()
    if s.chroma_host:
        client = chromadb.HttpClient(host=s.chroma_host, port=s.chroma_port)
    else:
        client = chromadb.PersistentClient(path=str(s.data_dir / "chroma"))
    return VectorStore(client)
