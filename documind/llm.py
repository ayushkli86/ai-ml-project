"""LLM providers (all streaming) and the grounded-answer prompt."""
import json
import os
from collections.abc import Iterator
from functools import lru_cache
from typing import Protocol

import httpx

from documind.config import get_settings
from documind.vectorstore import Hit

SYSTEM_PROMPT = (
