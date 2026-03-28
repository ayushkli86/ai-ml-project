"""Embedding providers. 'ollama' is the real one; 'hash' is an offline deterministic fallback for dev/tests."""
import hashlib
import math
import re
from functools import lru_cache
from typing import Protocol

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from documind.config import get_settings


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _transient(exc: BaseException) -> bool:
    """Retry network failures and 5xx/429; a 4xx (bad model name, bad input) will not fix itself."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500 or exc.response.status_code == 429
    return isinstance(exc, httpx.TransportError)


class OllamaEmbedder:
    def __init__(self, base_url: str, model: str, batch_size: int = 32, timeout: float = 60.0) -> None:
        self.url = base_url.rstrip("/") + "/api/embed"
        self.model = model
        self.batch_size = batch_size
        self.client = httpx.Client(timeout=httpx.Timeout(timeout, connect=5.0))

    @retry(retry=retry_if_exception(_transient), stop=stop_after_attempt(3),
           wait=wait_exponential(min=0.5, max=4), reraise=True)
    def _post(self, batch: list[str]) -> list[list[float]]:
        r = self.client.post(self.url, json={"model": self.model, "input": batch})
        r.raise_for_status()
        return r.json()["embeddings"]

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            out.extend(self._post(texts[i:i + self.batch_size]))
        return out


_TOKEN = re.compile(r"[a-z0-9]+")


class HashEmbedder:
    """Feature-hashed bag of words (+ bigrams), L2-normalised. Lexical only, but deterministic and dependency-free."""

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def _vec(self, text: str) -> list[float]:
        tokens = _TOKEN.findall(text.lower())
        feats = tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:])]
        v = [0.0] * self.dim
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
            v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]


@lru_cache
def get_embedder() -> Embedder:
    s = get_settings()
    if s.embedding_provider == "hash":
        return HashEmbedder()
    if s.embedding_provider == "ollama":
        return OllamaEmbedder(s.ollama_url, s.embedding_model, timeout=s.embed_timeout)
    raise ValueError(f"unknown EMBEDDING_PROVIDER: {s.embedding_provider}")
