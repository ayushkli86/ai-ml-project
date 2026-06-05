"""Structured JSON logging, request IDs, and Prometheus metrics."""
import contextvars
import json
import logging
import time
import uuid

