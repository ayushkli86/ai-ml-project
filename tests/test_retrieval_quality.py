"""Regression tests for hybrid retrieval's lexical matching threshold."""

from documind.retrieval import BM25, tokenize


def test_bm25_does_not_rank_a_passage_for_one_common_word():
    index = BM25([
        tokenize("Personal information is retained only for as long as necessary."),
        tokenize("The warranty covers manufacturing defects for twelve months."),
    ])

    # "long" is the only shared token with the privacy passage. It must not
    # outrank the semantic warranty match in the hybrid retriever.
    assert index.search(tokenize("How long are manufacturing faults covered?"), limit=10) == []


def test_bm25_keeps_exact_single_token_and_identifier_searches():
    index = BM25([
        tokenize("Clause 7.3 controls termination of the agreement."),
        tokenize("The weather is pleasant in spring."),
    ])

    assert index.search(tokenize("termination"), limit=10)[0][0] == 0
    assert index.search(tokenize("7.3"), limit=10)[0][0] == 0


def test_bm25_requires_two_matching_terms_for_multi_term_queries():
    index = BM25([
        tokenize("The privacy policy retains personal information."),
        tokenize("Warranty coverage protects against manufacturing defects."),
    ])

    assert index.search(tokenize("personal long"), limit=10) == []
    assert index.search(tokenize("personal information"), limit=10)[0][0] == 0
