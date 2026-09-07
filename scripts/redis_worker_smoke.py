#!/usr/bin/env python3
"""Smoke-test real Redis/RQ ingestion, delayed retries and workhorse recovery.

Usage:
  REDIS_URL=redis://127.0.0.1:6379/15 .venv/bin/python scripts/redis_worker_smoke.py

