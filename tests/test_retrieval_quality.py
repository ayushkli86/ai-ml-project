"""Regression tests for hybrid retrieval's lexical matching threshold."""

from documind.retrieval import BM25, tokenize


def test_bm25_does_not_rank_a_passage_for_one_common_word():
