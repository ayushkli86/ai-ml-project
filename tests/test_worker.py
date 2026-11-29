from types import SimpleNamespace

import documind.worker as worker


def test_worker_enables_scheduler_for_delayed_retries(monkeypatch):
    calls = {}

