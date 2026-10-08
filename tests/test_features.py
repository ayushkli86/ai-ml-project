"""Auth flows, scopes, idempotency, hybrid retrieval, caching, webhooks, WebSocket, metrics, queue behaviour."""
import dataclasses
import hashlib
import hmac
import json

import pytest
from conftest import auth, bearer, make_pdf, register, upload

BILLING = "Invoices are payable within thirty days. Late payments incur a two percent monthly fee."
WARRANTY = "The warranty covers manufacturing defects for twelve months from the purchase date."


# ---------- refresh rotation / reuse detection ----------
def test_refresh_rotation_and_reuse_detection(client):
    t1 = register(client)
