from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from documind import webhooks


def test_webhook_connects_to_validated_ip_but_preserves_hostname(monkeypatch):
    received = {}

