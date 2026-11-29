from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from documind import webhooks


def test_webhook_connects_to_validated_ip_but_preserves_hostname(monkeypatch):
    received = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received["host"] = self.headers.get("Host")
            received["path"] = self.path
            received["body"] = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(
            webhooks, "_resolve_callback_addresses",
            lambda hostname, port, allow_private: ["127.0.0.1"],
        )
        port = server.server_address[1]
        url = f"http://callback.example:{port}/signed-hook"
        webhooks._post(url, b'{"ping":true}', {"Content-Type": "application/json"}, 2.0)

        assert received["host"] == f"callback.example:{port}"
        assert received["path"] == "/signed-hook"
        assert received["body"] == b'{"ping":true}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_dns_answer_with_any_non_global_address_is_rejected(monkeypatch):
    import socket

    answers = [
        (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("1.1.1.1", 443)),
        (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 443)),
    ]
    monkeypatch.setattr(webhooks.socket, "getaddrinfo", lambda *args, **kwargs: answers)

    with pytest.raises(ValueError, match="globally routable"):
        webhooks._resolve_callback_addresses("mixed.example", 443, allow_private=False)
