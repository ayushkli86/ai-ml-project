"""Retrieval + grounded answering. Yields structured events so the API can stream them as SSE or collect them."""
import hashlib
import json
from collections.abc import Iterator

from documind import obs, retrieval
from documind.config import get_settings
from documind.embeddings import get_embedder
from documind.kv import get_kv
from documind.llm import SYSTEM_PROMPT, build_user_prompt, get_llm
from documind.vectorstore import Hit, VectorStore

NO_ANSWER = "I could not find an answer to that in your documents."


