from types import SimpleNamespace

import documind.worker as worker


def test_worker_enables_scheduler_for_delayed_retries(monkeypatch):
    calls = {}

    class FakeWorker:
        def __init__(self, queues, connection):
            calls["queues"] = queues
            calls["connection"] = connection

        def work(self, *, with_scheduler=False):
            calls["with_scheduler"] = with_scheduler

    connection = object()
