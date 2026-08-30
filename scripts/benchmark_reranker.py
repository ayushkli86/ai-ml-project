"""Small controlled benchmark for the optional cross-encoder.

Run after installing requirements-rerank.txt:
    RERANK_MODEL=cross-encoder/ms-marco-MiniLM-L-6-v2 .venv/bin/python scripts/benchmark_reranker.py

This is a smoke benchmark, not a substitute for evaluating a representative corpus.
"""
from __future__ import annotations

import math
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import torch

from documind.retrieval import rerank
from documind.vectorstore import Hit


CASES = [
    (
        "What is the warranty period?",
        "The product is covered by a two-year manufacturing warranty.",
        "Personal information is retained only as long as necessary.",
    ),
    (
        "How do I reset my password?",
        "Open account recovery, enter your email, and follow the password reset link.",
        "Orders are normally dispatched within two business days.",
    ),
    (
        "Is there a cancellation fee?",
        "A cancellation fee of 10 percent applies after confirmation.",
        "The product includes a twelve-month limited warranty.",
    ),
    (
        "When is the invoice payment due?",
        "Payment is due within 30 calendar days from the invoice date.",
        "Customer account data is encrypted at rest.",
    ),
    (
        "How long does delivery take?",
        "Delivery usually takes three to five business days after dispatch.",
        "You can pay by card, bank transfer, or cash.",
    ),
]


def make_hit(index: int, text: str) -> Hit:
    return Hit(
        doc_id=f"benchmark-{index}",
        filename="benchmark.pdf",
        page=1,
        chunk_index=index,
        text=text,
        score=0.0,
    )


def main() -> None:
    model_name = os.getenv(
        "RERANK_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2"
    )
    print(f"Model: {model_name}")
    print(f"Device: {'cuda' if torch.cuda.is_available() else 'cpu'}")

    # Load and warm up once so per-query measurements exclude model initialisation.
    warm_question, positive, negative = CASES[0]
    rerank(warm_question, [make_hit(0, negative), make_hit(1, positive)])

    latencies: list[float] = []
    correct = 0
    for index, (question, positive, negative) in enumerate(CASES, 1):
        candidates = [make_hit(index * 2, negative), make_hit(index * 2 + 1, positive)]
        started = time.perf_counter()
        ranked = rerank(question, candidates)
        elapsed = time.perf_counter() - started
        latencies.append(elapsed)
        passed = ranked[0].text == positive
        correct += int(passed)
        print(
            f"{index}. top1={'PASS' if passed else 'FAIL'} "
            f"latency={elapsed * 1000:.1f} ms "
            f"scores={[round(hit.score, 4) for hit in ranked]}"
        )

    p95_index = min(len(latencies) - 1, math.ceil(0.95 * len(latencies)) - 1)
    print(f"Recall@1: {correct}/{len(CASES)} ({correct / len(CASES):.0%})")
    print(f"Mean warm latency: {statistics.mean(latencies) * 1000:.1f} ms")
    print(f"P95 warm latency: {sorted(latencies)[p95_index] * 1000:.1f} ms")


if __name__ == "__main__":
    main()
