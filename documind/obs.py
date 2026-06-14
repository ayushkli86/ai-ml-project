"""Structured JSON logging, request IDs, and Prometheus metrics."""
import contextvars
import json
import logging
import time
import uuid

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

# A private registry (not the global default) keeps imports idempotent and lets us control what is exposed.
REGISTRY = CollectorRegistry()

HTTP_REQUESTS = Counter("documind_http_requests_total", "HTTP requests", ["method", "path", "status"], registry=REGISTRY)
HTTP_LATENCY = Histogram("documind_http_request_seconds", "HTTP request latency", ["method", "path"], registry=REGISTRY,
                         buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60))
INGEST_SECONDS = Histogram("documind_ingest_seconds", "Document ingestion duration", registry=REGISTRY,
                           buckets=(0.5, 1, 2, 5, 10, 30, 60, 120, 300))
INGEST_TOTAL = Counter("documind_ingest_total", "Documents ingested", ["status"], registry=REGISTRY)
RETRIEVAL_HITS = Histogram("documind_retrieval_hits", "Chunks passed to the LLM per question", registry=REGISTRY,
                           buckets=(0, 1, 2, 3, 5, 8, 13))
ANSWER_CACHE = Counter("documind_answer_cache_total", "Answer cache lookups", ["result"], registry=REGISTRY)
LLM_ERRORS = Counter("documind_llm_errors_total", "LLM provider failures", registry=REGISTRY)
WEBHOOKS = Counter("documind_webhook_deliveries_total", "Outbound webhook deliveries", ["result"], registry=REGISTRY)
AUTH_EVENTS = Counter("documind_auth_events_total", "Security-relevant auth events", ["event"], registry=REGISTRY)


def metrics_payload() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {"ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"), "level": record.levelname,
                   "logger": record.name, "msg": record.getMessage(), "request_id": request_id_var.get()}
        extra = getattr(record, "fields", None)
        if extra:
            payload.update(extra)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def setup_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    if any(getattr(h, "_documind", False) for h in root.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    handler._documind = True  # type: ignore[attr-defined]
    root.handlers = [handler]
    root.setLevel(level.upper())
    logging.getLogger("uvicorn.access").disabled = True  # replaced by our own access log line


class ObservabilityMiddleware:
    """Pure-ASGI (so it never buffers SSE streams): request id, access log, request metrics."""

    def __init__(self, app) -> None:
        self.app = app
        self.log = logging.getLogger("documind.access")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        incoming = dict(scope["headers"]).get(b"x-request-id", b"").decode()[:64]
        rid = incoming or uuid.uuid4().hex[:16]
        token = request_id_var.set(rid)
        start = time.perf_counter()
        status = {"code": 500}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", rid.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - start
            route = scope.get("route")
            path = getattr(route, "path", None) or "unmatched"  # route template: bounded label cardinality
            method = scope["method"]
            HTTP_REQUESTS.labels(method, path, str(status["code"])).inc()
            HTTP_LATENCY.labels(method, path).observe(elapsed)
            self.log.info("request", extra={"fields": {"method": method, "path": scope["path"], "status": status["code"],
                                                       "ms": round(elapsed * 1000, 1)}})
            request_id_var.reset(token)
