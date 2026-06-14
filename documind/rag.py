"""Retrieval + grounded answering. Yields structured events so the API can stream them as SSE or collect them."""
import hashlib
import json
from collections.abc import Iterator

from documind import obs, retrieval
