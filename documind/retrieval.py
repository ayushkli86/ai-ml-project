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
