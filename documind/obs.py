"""Structured JSON logging, request IDs, and Prometheus metrics."""
import contextvars
import json
import logging
import time
import uuid

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

# A private registry (not the global default) keeps imports idempotent and lets us control what is exposed.
REGISTRY = CollectorRegistry()
