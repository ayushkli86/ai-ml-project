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
    monkeypatch.setattr(worker, "setup_logging", lambda level: None)
    monkeypatch.setattr(worker, "get_settings", lambda: SimpleNamespace(log_level="WARNING"))
    monkeypatch.setattr(worker, "make_redis", lambda **kwargs: connection)
    monkeypatch.setattr(worker, "Queue", lambda name, connection: (name, connection))
    monkeypatch.setattr(worker, "Worker", FakeWorker)

    assert worker.main() == 0
    assert calls["queues"] == [("documind", connection)]
    assert calls["connection"] is connection
    assert calls["with_scheduler"] is True
