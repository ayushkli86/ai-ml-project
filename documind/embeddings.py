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
