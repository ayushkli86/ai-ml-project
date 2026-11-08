import json

import pytest

from documind.llm import SYSTEM_PROMPT, build_user_prompt
from documind.vectorstore import Hit


ATTACKS = [
