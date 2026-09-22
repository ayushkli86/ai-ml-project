import importlib
import sys

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(params=["memory", "redis"])
def client(request, tmp_path, monkeypatch):
    """Fresh app per test: temp data dir, offline embeddings, extractive LLM (no external services).

