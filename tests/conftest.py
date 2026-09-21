import importlib
import sys

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(params=["memory", "redis"])
