"""Embedding providers. 'ollama' is the real one; 'hash' is an offline deterministic fallback for dev/tests."""
import hashlib
import math
