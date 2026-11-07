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
    r = client.post("/auth/refresh", json={"refresh_token": t1["refresh_token"]})
    assert r.status_code == 200
    t2 = r.json()
    assert t2["refresh_token"] != t1["refresh_token"]
    assert client.get("/documents", headers=bearer(t2["access_token"])).status_code == 200

    # replaying the OLD refresh token = theft signal: rejected AND the whole family is revoked
    replay = client.post("/auth/refresh", json={"refresh_token": t1["refresh_token"]})
    assert replay.status_code == 401 and "reuse" in replay.json()["detail"]
    assert client.post("/auth/refresh", json={"refresh_token": t2["refresh_token"]}).status_code == 401


def test_access_token_cannot_be_used_as_refresh_and_vice_versa(client):
    t = register(client)
    assert client.post("/auth/refresh", json={"refresh_token": t["access_token"]}).status_code == 401
    assert client.get("/documents", headers=bearer(t["refresh_token"])).status_code == 401


def test_logout_revokes_session(client):
    t = register(client)
    assert client.post("/auth/logout", json={"refresh_token": t["refresh_token"]}).status_code == 204
    assert client.post("/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401


# ---------- scopes / RBAC / client credentials ----------
def test_client_credentials_scopes_are_enforced(client):
    h = auth(client)
    doc_id = upload(client, h, [BILLING]).json()["id"]
    created = client.post("/clients", headers=h, json={"name": "reader", "scopes": ["documents:read", "query"]})
    assert created.status_code == 201
    cid, secret = created.json()["client_id"], created.json()["client_secret"]

    form = {"grant_type": "client_credentials", "client_id": cid, "client_secret": secret}
    tok = client.post("/oauth/token", data=form)
    assert tok.status_code == 200 and set(tok.json()["scope"].split()) == {"documents:read", "query"}
    ch = bearer(tok.json()["access_token"])
    assert client.get(f"/documents/{doc_id}", headers=ch).status_code == 200          # read: allowed
    assert client.post("/query", headers=ch, json={"question": "invoices payable days"}).status_code == 200
    assert upload(client, ch, [WARRANTY]).status_code == 403                           # write: no scope
    assert client.delete(f"/documents/{doc_id}", headers=ch).status_code == 403
    assert client.post("/clients", headers=ch, json={"name": "x"}).status_code == 403  # cannot mint more clients

    assert client.post("/oauth/token", data={**form, "scope": "documents:write"}).status_code == 400
    assert client.post("/oauth/token", data={**form, "client_secret": "nope"}).status_code == 401

    assert client.delete(f"/clients/{cid}", headers=h).status_code == 204              # revoked clients stop working
    assert client.get("/documents", headers=ch).status_code == 401                      # existing access tokens are revoked immediately
    assert client.post("/oauth/token", data=form).status_code == 401


def test_clients_cannot_be_granted_privileged_scopes(client):
    h = auth(client)
    for scopes in (["admin"], ["clients:manage"], []):
        assert client.post("/clients", headers=h, json={"name": "x", "scopes": scopes}).status_code == 422


def test_admin_scope_only_for_admin_role(client):
    user, admin = auth(client, "user@example.com"), auth(client, "admin@example.com")
    assert client.get("/admin/stats", headers=user).status_code == 403
    stats = client.get("/admin/stats", headers=admin)
    assert stats.status_code == 200 and stats.json()["users"] == 2


# ---------- idempotency ----------
def test_idempotency_key_makes_retries_safe(client):
    h = auth(client)
    key = {"Idempotency-Key": "upload-key-0001"}
    pdf = ("a.pdf", make_pdf([BILLING]), "application/pdf")
    first = client.post("/documents", headers={**h, **key}, files={"file": pdf})
    again = client.post("/documents", headers={**h, **key}, files={"file": pdf})
    assert first.status_code == 202 and again.status_code in (200, 202)
    assert first.json()["id"] == again.json()["id"] and again.headers.get("Idempotent-Replay") == "true"
    assert len(client.get("/documents", headers=h).json()) == 1

    other = client.post("/documents", headers={**h, **key},
                        files={"file": ("b.pdf", make_pdf([WARRANTY]), "application/pdf")})
    assert other.status_code == 422
    assert client.post("/documents", headers={**h, "Idempotency-Key": "short"}, files={"file": pdf}).status_code == 422


# ---------- hybrid retrieval ----------
def test_bm25_ranks_exact_terms():
    from documind.retrieval import BM25, tokenize
    docs = [tokenize(t) for t in ["clause 7.3 governs termination of the agreement",
                                  "the weather in kathmandu is mild in spring",
                                  "payment terms and late fees"]]
    top = BM25(docs).search(tokenize("termination clause 7.3"), limit=3)
    assert top[0][0] == 0 and len(top) == 1


def test_fusion_keeps_lexical_only_hits_and_drops_noise():
    from documind.retrieval import fuse
    from documind.vectorstore import Hit

    def mk(i, **kw):
        return Hit("d", "f.pdf", 1, i, f"text {i}", score=0.0, **kw)

    vector = [mk(0, vector_score=0.9), mk(1, vector_score=0.02)]       # 1 is semantically irrelevant
    lexical = [mk(2, bm25_score=4.0), mk(0, bm25_score=1.0)]           # 2 only matches by exact term
    fused = fuse(vector, lexical, min_vector_score=0.15)
    assert [h.chunk_index for h in fused] == [0, 2]                    # 0 is in both lists -> ranked first
    assert fused[0].vector_score == 0.9 and fused[0].bm25_score == 1.0
    assert fused[0].score == pytest.approx((1 / 61 + 1 / 62) / (2 / 61))


def test_reranker_reorders_candidates(client, monkeypatch):
    import documind.retrieval as retrieval
    h = auth(client)
    upload(client, h, [BILLING, WARRANTY])

    class FakeCrossEncoder:  # prefers whichever passage mentions "warranty"
        def predict(self, pairs):
            return [5.0 if "warranty" in text.lower() else -5.0 for _, text in pairs]

    base = retrieval.get_settings()
    monkeypatch.setattr(retrieval, "get_settings", lambda: dataclasses.replace(base, reranker="cross-encoder"))
    monkeypatch.setattr(retrieval, "_load_cross_encoder", lambda name: FakeCrossEncoder())
    # the question matches BOTH pages ("days"/"months" are decoys): the reranker must put the warranty page first
    res = client.post("/query", headers=h,
                      json={"question": "what is covered and what is payable within days or months"}).json()
    assert res["sources"][0]["page"] == 2 and res["sources"][0]["score"] > 0.9


def test_reranker_failure_falls_back_to_fused_order(client, monkeypatch):
    import documind.retrieval as retrieval
    h = auth(client)
    upload(client, h, [BILLING])
    base = retrieval.get_settings()
    monkeypatch.setattr(retrieval, "get_settings", lambda: dataclasses.replace(base, reranker="cross-encoder"))

    def boom(name):
        raise RuntimeError("no model")

    monkeypatch.setattr(retrieval, "_load_cross_encoder", boom)
    res = client.post("/query", headers=h, json={"question": "invoices payable within days"})
    assert res.status_code == 200 and res.json()["sources"]


# ---------- answer cache ----------
def test_answer_cache_key_changes_when_embedding_or_reranker_changes(monkeypatch):
    import dataclasses
    import documind.rag as rag
    base = rag.get_settings()
    monkeypatch.setattr(rag.VectorStore, "corpus_version", staticmethod(lambda owner_id: "v1"))
    first = rag._cache_key(1, "same question", None)
    monkeypatch.setattr(rag, "get_settings", lambda: dataclasses.replace(base, embedding_model="another-embedder"))
    second = rag._cache_key(1, "same question", None)
    monkeypatch.setattr(rag, "get_settings", lambda: dataclasses.replace(base, rerank_model="another-reranker"))
    third = rag._cache_key(1, "same question", None)
    assert len({first, second, third}) == 3


def test_answer_cache_hits_and_invalidates_on_new_document(client):
    h = auth(client)
    upload(client, h, [BILLING])
    q = {"question": "When are invoices payable?"}
    assert client.post("/query", headers=h, json=q).json()["cached"] is False
    assert client.post("/query", headers=h, json=q).json()["cached"] is True
    upload(client, h, [WARRANTY])                                    # corpus changed -> new cache key
    assert client.post("/query", headers=h, json=q).json()["cached"] is False
    other = auth(client, "b@example.com")                            # cache is per user
    assert client.post("/query", headers=other, json=q).json()["sources"] == []


# ---------- webhooks ----------
@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/x", "http://user:pw@example.com/",
                                 "http://127.0.0.1:9/hook", "http://localhost/hook", "http://169.254.169.254/latest",
                                 "http://10.0.0.5/hook", "http://100.64.0.1/hook", "http://192.0.0.1/hook",
                                 "http://[::1]/hook", "http://example.com:99999/hook", "not a url"])
def test_webhook_url_ssrf_guard(url):
    from documind import webhooks
    with pytest.raises(ValueError):
        webhooks.validate_callback_url(url)


def test_upload_rejects_internal_callback_url(client):
    h = auth(client)
    r = client.post("/documents", headers=h, data={"callback_url": "http://127.0.0.1:9/hook"},
                    files={"file": ("a.pdf", make_pdf([BILLING]), "application/pdf")})
    assert r.status_code == 422 and client.get("/documents", headers=h).json() == []


def test_webhook_is_signed_and_delivered(client, monkeypatch):
    import documind.webhooks as webhooks
    base = webhooks.get_settings()
    monkeypatch.setattr(webhooks, "get_settings", lambda: dataclasses.replace(base, webhook_allow_private=True))
    monkeypatch.setattr(webhooks, "_resolve_callback_addresses", lambda host, port, allow: ["127.0.0.1"])
    sent = {}

    def fake_post(url, body, headers, timeout):
        sent.update(url=url, body=body, headers=headers, redirects=False)

    monkeypatch.setattr(webhooks, "_post", fake_post)
    h = auth(client)
    r = client.post("/documents", headers=h, data={"callback_url": "http://receiver.internal/hook"},
                    files={"file": ("a.pdf", make_pdf([BILLING]), "application/pdf")})
    assert r.status_code == 202
    payload = json.loads(sent["body"])
    assert payload["event"] == "document.processed" and payload["data"]["status"] == "ready"
    assert payload["data"]["id"] == r.json()["id"] and sent["redirects"] is False
    ts = sent["headers"]["X-DocuMind-Timestamp"]
    mac = hmac.new(base.webhook_secret.encode(), ts.encode() + b"." + sent["body"], hashlib.sha256)
    assert hmac.compare_digest(sent["headers"]["X-DocuMind-Signature"], "sha256=" + mac.hexdigest())


def test_webhook_retries_5xx_but_not_4xx(monkeypatch):
    import documind.webhooks as webhooks
    base = webhooks.get_settings()
    monkeypatch.setattr(webhooks, "get_settings", lambda: dataclasses.replace(base, webhook_allow_private=True))
    monkeypatch.setattr(webhooks, "_resolve_callback_addresses", lambda host, port, allow: ["127.0.0.1"])
    monkeypatch.setattr(webhooks._post.retry, "sleep", lambda seconds: None)
    calls = []

    class FakeResponse:
        def __init__(self, status):
            self.status, self.headers = status, []
        def read(self):
            return b""
        def close(self):
            pass

    def install_statuses(status_codes):
        class FakePool:
            def __init__(self, **kwargs):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def handle_request(self, request):
                calls.append(1)
                code = status_codes[min(len(calls) - 1, len(status_codes) - 1)]
                return FakeResponse(code)
        monkeypatch.setattr(webhooks.httpcore, "ConnectionPool", FakePool)

    install_statuses([503, 503, 200])
    assert webhooks.deliver("http://x.internal/h", "e", {}) is True and len(calls) == 3
    calls.clear()
    install_statuses([400])
    assert webhooks.deliver("http://x.internal/h", "e", {}) is False and len(calls) == 1


# ---------- websocket ----------
def test_websocket_reports_ready_and_enforces_ownership(client):
    t = register(client)
    doc_id = upload(client, bearer(t["access_token"]), [BILLING]).json()["id"]
    with client.websocket_connect(f"/ws/documents/{doc_id}?token={t['access_token']}") as ws:
        msg = ws.receive_json()
        assert msg["id"] == doc_id and msg["status"] == "ready" and msg["chunks"] >= 1

    other = register(client, "b@example.com")
    with client.websocket_connect(f"/ws/documents/{doc_id}?token={other['access_token']}") as ws:
        assert ws.receive_json() == {"error": "not found"}
    with client.websocket_connect(f"/ws/documents/{doc_id}?token=garbage") as ws:
        assert ws.receive_json() == {"error": "unauthorized"}


# ---------- observability ----------
def test_health_ready_request_id_and_metrics(client):
    assert client.get("/health").json()["status"] == "ok"
    ready = client.get("/ready").json()
    assert ready["status"] == "ready" and ready["checks"]["database"] == "ok"
    assert ready["checks"]["vector_store"] == "ok"
    assert ("redis" in ready["checks"]) == (client.mode == "redis")

    assert client.get("/health", headers={"X-Request-ID": "trace-123"}).headers["x-request-id"] == "trace-123"
    assert len(client.get("/health").headers["x-request-id"]) >= 8

    h = auth(client)
    doc_id = upload(client, h, [BILLING]).json()["id"]
    client.get(f"/documents/{doc_id}", headers=h)
    client.post("/query", headers=h, json={"question": "invoices payable days"})
    text = client.get("/metrics", headers=bearer("test-metrics-token")).text
    assert 'path="/documents/{doc_id}"' in text                      # route template, not the raw id
    assert doc_id not in text
    assert 'documind_ingest_total{status="ready"} 1.0' in text
    assert "documind_answer_cache_total" in text and "documind_retrieval_hits_bucket" in text


def test_metrics_token_protects_endpoint(client, monkeypatch):
    import documind.main as main
    base = main.get_settings()
    monkeypatch.setattr(main, "get_settings", lambda: dataclasses.replace(base, metrics_token="s3cret"))
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers=bearer("wrong")).status_code == 401
    assert client.get("/metrics", headers=bearer("s3cret")).status_code == 200


def test_metrics_disabled_when_no_token_is_configured(client, monkeypatch):
    import documind.main as main
    base = main.get_settings()
    monkeypatch.setattr(main, "get_settings", lambda: dataclasses.replace(base, metrics_token=""))
    assert client.get("/metrics").status_code == 404


def test_auth_endpoints_are_rate_limited_by_peer_ip(client, monkeypatch):
    import documind.main as main
    base = main.get_settings()
    monkeypatch.setattr(main, "get_settings", lambda: dataclasses.replace(base, auth_rate_limit_per_min=2))
    payload = {"email": "victim@example.com", "password": "wrong-password"}
    first = client.post("/auth/login", json=payload)
    second = client.post("/auth/login", json=payload)
    blocked = client.post("/auth/login", json=payload, headers={"X-Forwarded-For": "203.0.113.99"})
    assert first.status_code == second.status_code == 401
    assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) >= 1


def test_auth_failures_are_counted(client):
    register(client)
    client.post("/auth/login", json={"email": "a@example.com", "password": "wrong-password"})
    t = register(client, "b@example.com")
    client.post("/auth/refresh", json={"refresh_token": t["refresh_token"]})
    client.post("/auth/refresh", json={"refresh_token": t["refresh_token"]})
    text = client.get("/metrics", headers=bearer("test-metrics-token")).text
    assert 'documind_auth_events_total{event="login_failed"} 1.0' in text
    assert 'documind_auth_events_total{event="refresh_reuse"} 1.0' in text


# ---------- ingestion lifecycle ----------
def test_delete_removes_uploaded_file(client, tmp_path):
    h = auth(client)
    doc_id = upload(client, h, [BILLING]).json()["id"]
    f = tmp_path / "uploads" / f"{doc_id}.pdf"
    assert f.exists()
    client.delete(f"/documents/{doc_id}", headers=h)
    assert not f.exists()


def test_failed_document_leaves_no_vectors_and_can_be_retried(client, monkeypatch):
    import documind.jobs as jobs
    h = auth(client)
    embedder = jobs.get_embedder()
    real_embed = embedder.embed
    state = {"fail": True}

    def flaky_embed(texts):
        if state["fail"]:
            raise RuntimeError("embedding service down")
        return real_embed(texts)

    monkeypatch.setattr(embedder, "embed", flaky_embed)
    doc = upload(client, h, [BILLING]).json()
    doc = client.get(f"/documents/{doc['id']}", headers=h).json()
    assert doc["status"] == "failed" and "embedding service down" in doc["error"]
    assert jobs.get_vectorstore().corpus(1) == []                    # nothing searchable left behind

    assert client.post(f"/documents/{doc['id']}/retry", headers=h).status_code == 202
    assert client.get(f"/documents/{doc['id']}", headers=h).json()["status"] == "failed"   # still down
    state["fail"] = False
    assert client.post(f"/documents/{doc['id']}/retry", headers=h).status_code == 202
    assert client.get(f"/documents/{doc['id']}", headers=h).json()["status"] == "ready"
    assert client.post(f"/documents/{doc['id']}/retry", headers=h).status_code == 409      # only failed docs


def test_enqueue_failure_marks_document_failed_instead_of_hanging(client, monkeypatch):
    import documind.main as main

    def boom(*args, **kwargs):
        raise ConnectionError("queue down")

    monkeypatch.setattr(main.jobs, "enqueue", boom)
    h = auth(client)
    doc = upload(client, h, [BILLING]).json()
    doc = client.get(f"/documents/{doc['id']}", headers=h).json()
    assert doc["status"] == "failed" and "enqueue" in doc["error"]


# ---------- real async queue semantics (API enqueues, a worker processes) ----------
def test_upload_is_processed_by_worker_not_api(client, monkeypatch):
    if client.mode != "redis":
        pytest.skip("needs the redis-backed queue")
    from rq import Queue, SimpleWorker
    import documind.jobs as jobs
    from documind.kv import make_redis

    base = jobs.get_settings()
    monkeypatch.setattr(jobs, "get_settings", lambda: dataclasses.replace(base, queue_sync=False))
    h = auth(client)
    doc = upload(client, h, [BILLING]).json()
    assert client.get(f"/documents/{doc['id']}", headers=h).json()["status"] == "processing"   # API did not ingest
    assert client.post("/query", headers=h, json={"question": "invoices payable days"}).json()["sources"] == []

    conn = make_redis(decode_responses=False)
    queue = Queue(jobs.QUEUE_NAME, connection=conn)
    assert len(queue) == 1
    SimpleWorker([queue], connection=conn).work(burst=True)                                      # what `python -m documind.worker` does
    assert client.get(f"/documents/{doc['id']}", headers=h).json()["status"] == "ready"
    res = client.post("/query", headers=h, json={"question": "invoices payable days"}).json()
    assert res["sources"] and res["sources"][0]["page"] == 1


def test_enqueue_returns_false_without_redis(client):
    import documind.jobs as jobs
    assert jobs.enqueue("nope", 1, "/nowhere.pdf", "x.pdf") is (client.mode == "redis")
