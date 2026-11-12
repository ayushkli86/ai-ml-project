"""Tests for optional cross-encoder reranking and its safe fallback behavior."""

from types import SimpleNamespace

import pytest

from documind import retrieval
from documind.vectorstore import Hit


def _hit(index: int, text: str, score: float = 0.5) -> Hit:
    return Hit(
        doc_id="doc-1",
        filename="manual.pdf",
        page=1,
        chunk_index=index,
        text=text,
        score=score,
        vector_score=score,
    )

