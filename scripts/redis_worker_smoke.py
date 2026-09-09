#!/usr/bin/env python3
"""Smoke-test real Redis/RQ ingestion, delayed retries and workhorse recovery.

Usage:
  REDIS_URL=redis://127.0.0.1:6379/15 .venv/bin/python scripts/redis_worker_smoke.py

Uses temporary SQLite and Chroma storage plus hash embeddings. It never connects
to the application's configured database or persistent document storage.
"""
from __future__ import annotations

import multiprocessing
import os
import signal
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from conftest import make_pdf  # noqa: E402


