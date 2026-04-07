"""Ingestion job and queue dispatch.

With REDIS_URL set, ingestion runs on an RQ worker (`python -m documind.worker`), so uploads return immediately and
the API stays responsive. Without Redis it falls back to FastAPI background tasks in the API process.
"""
import logging
import time
from pathlib import Path

from documind import obs, webhooks
from documind.config import get_settings
