#!/usr/bin/env python3
"""Smoke-test real Redis/RQ ingestion, delayed retries and workhorse recovery.

Usage:
  REDIS_URL=redis://127.0.0.1:6379/15 .venv/bin/python scripts/redis_worker_smoke.py

Uses temporary SQLite and Chroma storage plus hash embeddings. It never connects
to the application's configured database or persistent document storage.
"""
from __future__ import annotations

import multiprocessing
import os
import signal
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from conftest import make_pdf  # noqa: E402


def fail_once(redis_url: str, key: str) -> int:
    """Importable RQ probe: fail on first run, succeed on the retry."""
    from redis import Redis

    attempts = Redis.from_url(redis_url).incr(key)
    if attempts == 1:
        raise RuntimeError("intentional first-attempt failure for retry smoke test")
    return int(attempts)


def crash_once(redis_url: str, counter_key: str, pid_key: str) -> int:
    """Record the RQ workhorse PID, hang on attempt one, and finish on retry."""
    from redis import Redis

    conn = Redis.from_url(redis_url)
    attempt = int(conn.incr(counter_key))
    conn.set(pid_key, str(os.getpid()))
    if attempt == 1:
        time.sleep(60)
    return attempt


def run_crash_probe_worker(redis_url: str) -> None:
    """Separate worker process so the smoke test can SIGKILL its workhorse."""
    from redis import Redis
    from rq import Queue, Worker

    conn = Redis.from_url(redis_url)
    queue = Queue("documind-crash-probe", connection=conn)
    Worker([queue], connection=conn).work(with_scheduler=True, max_idle_time=8)


def main() -> int:
    redis_url = os.getenv("REDIS_URL")
    if not redis_url:
        raise SystemExit("Set REDIS_URL to a disposable Redis database (for example redis://127.0.0.1:6379/15).")

    with tempfile.TemporaryDirectory(prefix="documind-redis-smoke-") as tmp:
        os.environ.update({
            "DOCUMIND_DATA_DIR": tmp,
            "DOCUMIND_DATABASE_URL": "",
            "JWT_SECRET": uuid.uuid4().hex + uuid.uuid4().hex,
            "REDIS_URL": redis_url,
            "QUEUE_SYNC": "false",
            "EMBEDDING_PROVIDER": "hash",
            "LLM_PROVIDER": "extractive",
            "MIN_SCORE": "0.05",
            "RATE_LIMIT_PER_MIN": "1000",
        })

        # The app caches settings, DB engines and providers at import time.
        for name in list(sys.modules):
            if name.startswith("documind"):
                del sys.modules[name]

        from fastapi.testclient import TestClient
        from redis import Redis
        from rq import Queue, Retry, SimpleWorker, Worker
        from rq.job import Job
        from documind.main import app

        conn = Redis.from_url(redis_url)
        try:
            conn.ping()
            with TestClient(app) as client:
                ready = client.get("/ready")
                assert ready.status_code == 200, ready.text
                assert ready.json()["checks"].get("redis") == "ok", ready.text
                print("PASS Redis dependency readiness")

                email = f"redis-smoke-{uuid.uuid4().hex[:12]}@example.test"
                registered = client.post(
                    "/auth/register",
                    json={"email": email, "password": "temporary-smoke-password"},
                )
                assert registered.status_code == 201, registered.text
                headers = {"Authorization": f"Bearer {registered.json()['access_token']}"}

                pdf = make_pdf([
                    "Warranty policy. Manufacturing defects are covered for 24 months after purchase.",
                    "Returns policy. Unused items may be returned within 21 days of delivery.",
                ])
                upload = client.post(
                    "/documents",
                    headers=headers,
                    files={"file": ("redis-worker-check.pdf", pdf, "application/pdf")},
                )
                assert upload.status_code == 202, upload.text
                doc = upload.json()
                assert doc["status"] == "processing", doc

                queue = Queue("documind", connection=conn)
                assert queue.count == 1, f"Expected one queued job, found {queue.count}"
                print("PASS API enqueued ingestion asynchronously in Redis")

                SimpleWorker([queue], connection=conn).work(burst=True)
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    doc = client.get(f"/documents/{doc['id']}", headers=headers).json()
                    if doc["status"] != "processing":
                        break
                    time.sleep(0.1)
                assert doc["status"] == "ready", doc
                assert doc["pages"] == 2 and doc["chunks"] >= 2, doc
                print(f"PASS RQ worker ingested PDF ({doc['pages']} pages, {doc['chunks']} chunks)")

                result = client.post(
                    "/query",
                    headers=headers,
                    json={"question": "How long are manufacturing defects covered?"},
                )
                assert result.status_code == 200, result.text
                answer = result.json()
                assert answer["sources"], answer
                assert "24 months" in answer["answer"].lower(), answer
                print("PASS retrieval returned a grounded answer with citations")

            # Verify delayed retry after an ordinary task exception.
            retry_key = f"documind-retry-smoke:{uuid.uuid4().hex}"
            retry_queue = Queue("documind-retry-smoke", connection=conn)
            retry_job = retry_queue.enqueue(
                "scripts.redis_worker_smoke.fail_once",
                redis_url,
                retry_key,
                retry=Retry(max=1, interval=[1]),
                result_ttl=60,
            )
            Worker([retry_queue], connection=conn).work(with_scheduler=True, max_idle_time=5)
            retry_job.refresh()
            assert retry_job.is_finished and retry_job.result == 2 and conn.get(retry_key) == b"2"
            print("PASS RQ scheduler promoted and completed a delayed retry")

            # Verify retry when the actual RQ workhorse process is killed.
            counter_key = f"documind-crash-counter:{uuid.uuid4().hex}"
            pid_key = f"documind-crash-pid:{uuid.uuid4().hex}"
            crash_queue = Queue("documind-crash-probe", connection=conn)
            crash_job = crash_queue.enqueue(
                "scripts.redis_worker_smoke.crash_once",
                redis_url,
                counter_key,
                pid_key,
                retry=Retry(max=1, interval=[1]),
                result_ttl=60,
            )
            worker_process = multiprocessing.get_context("fork").Process(
                target=run_crash_probe_worker,
                args=(redis_url,),
            )
            worker_process.start()
            try:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline and not conn.exists(pid_key):
                    time.sleep(0.1)
                workhorse_pid = conn.get(pid_key)
                assert workhorse_pid, "RQ workhorse did not start"
                os.kill(int(workhorse_pid), signal.SIGKILL)

                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    crash_job = Job.fetch(crash_job.id, connection=conn)
                    if crash_job.is_finished:
                        break
                    time.sleep(0.2)
                assert crash_job.is_finished and crash_job.result == 2
                assert conn.get(counter_key) == b"2"
                print("PASS killed RQ workhorse was retried and job completed")
            finally:
                if worker_process.is_alive():
                    worker_process.terminate()
                worker_process.join(timeout=5)

            print("RESULT: ALL REDIS WORKER CHECKS PASSED")
        finally:
            conn.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
