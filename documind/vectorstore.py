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
