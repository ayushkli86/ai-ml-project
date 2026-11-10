"""Tests for optional cross-encoder reranking and its safe fallback behavior."""

from types import SimpleNamespace

import pytest

from documind import retrieval
from documind.vectorstore import Hit

