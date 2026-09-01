#!/usr/bin/env python
"""End-to-end smoke test against a RUNNING DocuMind server (real embeddings + real LLM).

    python scripts/e2e_smoke.py [http://localhost:8000]

Uploads a 3-page PDF, waits for ingestion, then asks a question phrased WITHOUT the document's key words, so
only semantic (embedding) search can find the right page. Exits non-zero if any check fails.
"""
import json
import sys
import time
import uuid
from pathlib import Path

import httpx

