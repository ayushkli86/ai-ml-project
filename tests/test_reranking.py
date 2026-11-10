"""Tests for optional cross-encoder reranking and its safe fallback behavior."""

from types import SimpleNamespace

import pytest

from documind import retrieval
from documind.vectorstore import Hit


def _hit(index: int, text: str, score: float = 0.5) -> Hit:
    return Hit(
