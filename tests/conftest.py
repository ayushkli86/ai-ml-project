import importlib
import sys

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(params=["memory", "redis"])
def client(request, tmp_path, monkeypatch):
    """Fresh app per test: temp data dir, offline embeddings, extractive LLM (no external services).

    "memory": in-process rate limit / cache / FastAPI background tasks.
    "redis":  fakeredis for rate limit / cache / idempotency, and ingestion through an RQ queue run inline.
    """
    monkeypatch.setenv("DOCUMIND_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DOCUMIND_DATABASE_URL", "")
    monkeypatch.setenv("JWT_SECRET", "test-secret-test-secret-test-secret!")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "hash")
    monkeypatch.setenv("LLM_PROVIDER", "extractive")
    monkeypatch.setenv("MIN_SCORE", "0.05")
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "1000")
    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_MIN", "1000")
    monkeypatch.setenv("METRICS_TOKEN", "test-metrics-token")
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    if request.param == "redis":
        monkeypatch.setenv("REDIS_URL", "fakeredis://")
        monkeypatch.setenv("QUEUE_SYNC", "true")
    else:
        monkeypatch.delenv("REDIS_URL", raising=False)

    # drop cached singletons from any previous test, then reload so everything re-reads the env
    for name in [m for m in sys.modules if m.startswith("documind")]:
        del sys.modules[name]
    main = importlib.import_module("documind.main")
    with TestClient(main.app) as c:
        c.mode = request.param
        yield c


def make_pdf(pages: list[str]) -> bytes:
    """Build a minimal valid text PDF by hand (no extra dependency)."""
    objs: list[bytes] = []
    n = len(pages)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    font_id = 3 + 2 * n
    for i, text in enumerate(pages):
        content_id = 4 + 2 * i
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_id} 0 R "
                    f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>".encode())
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 50 700 Td ({escaped}) Tj ET".encode()
        objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return bytes(out)


def register(client: TestClient, email: str = "a@example.com", password: str = "password123") -> dict:
    r = client.post("/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    return r.json()


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def auth(client: TestClient, email: str = "a@example.com", password: str = "password123") -> dict:
    return bearer(register(client, email, password)["access_token"])


def upload(client: TestClient, headers: dict, pages: list[str], name: str = "doc.pdf"):
    return client.post("/documents", headers=headers, files={"file": (name, make_pdf(pages), "application/pdf")})
