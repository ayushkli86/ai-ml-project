"""Central configuration, read from environment variables (or a .env file loaded by the shell)."""
import os
import secrets
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

