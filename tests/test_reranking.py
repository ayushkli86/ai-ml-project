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


def test_rerank_orders_hits_by_cross_encoder_score(monkeypatch):
    class FakeCrossEncoder:
        def predict(self, pairs):
            assert pairs == [
                ("What is the warranty?", "Unrelated privacy policy."),
                ("What is the warranty?", "The warranty lasts two years."),
            ]
            return [-2.0, 3.0]

    monkeypatch.setattr(
        retrieval, "get_settings", lambda: SimpleNamespace(rerank_model="fake-model")
    )
    monkeypatch.setattr(
        retrieval, "_load_cross_encoder", lambda model_name: FakeCrossEncoder()
    )

    hits = [
        _hit(0, "Unrelated privacy policy."),
        _hit(1, "The warranty lasts two years."),
    ]

    ranked = retrieval.rerank("What is the warranty?", hits)

    assert [hit.chunk_index for hit in ranked] == [1, 0]
    assert ranked[0].score > ranked[1].score
    assert 0.0 <= ranked[0].score <= 1.0


def test_rerank_returns_single_candidate_without_loading_model(monkeypatch):
    def unexpected_load(_):
        raise AssertionError("model should not load for a single candidate")

    monkeypatch.setattr(retrieval, "_load_cross_encoder", unexpected_load)
    hits = [_hit(0, "Only candidate.")]

    assert retrieval.rerank("question", hits) is hits


def test_sigmoid_handles_extreme_cross_encoder_logits():
    assert retrieval._sigmoid(1000.0) == 1.0
    assert retrieval._sigmoid(-1000.0) == 0.0
    assert retrieval._sigmoid(0.0) == 0.5


def test_search_falls_back_to_hybrid_ranking_if_reranker_fails(monkeypatch):
    original = [_hit(0, "First vector result.", 0.9), _hit(1, "Second vector result.", 0.8)]

    class FakeStore:
        def query(self, owner_id, query_vector, k, doc_ids):
            return original

    monkeypatch.setattr(
        retrieval,
        "get_settings",
        lambda: SimpleNamespace(hybrid=False, reranker="cross-encoder", min_score=0.1),
    )
    monkeypatch.setattr(retrieval, "get_vectorstore", lambda: FakeStore())

    def failed_rerank(question, hits):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(retrieval, "rerank", failed_rerank)

    results = retrieval.search(1, "question", [0.1, 0.2], 2)

    assert [hit.chunk_index for hit in results] == [0, 1]


def test_missing_cross_encoder_dependency_has_actionable_error(monkeypatch):
    def missing_dependency(_):
        raise RuntimeError(
            "RERANKER=cross-encoder needs `pip install -r requirements-rerank.txt`"
        )

    monkeypatch.setattr(retrieval, "_load_cross_encoder", missing_dependency)

    with pytest.raises(RuntimeError, match="requirements-rerank.txt"):
        retrieval.rerank("question", [_hit(0, "first"), _hit(1, "second")])
