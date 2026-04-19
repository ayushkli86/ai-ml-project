"""Shared key-value state: rate limiting, answer cache, idempotency keys, corpus versions.

Backed by Redis when REDIS_URL is set (so state is shared across API replicas), otherwise by in-process
memory. If Redis becomes unreachable the service degrades instead of failing: rate limiting fails open,
caches miss, and the error is logged.
"""
import logging
import threading
import time
import uuid
from functools import lru_cache
from typing import Protocol

from documind.config import get_settings

log = logging.getLogger("documind.kv")


class KV(Protocol):
    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str, ttl: int | None = None) -> None: ...
    def setnx(self, key: str, value: str, ttl: int) -> bool: ...
    def delete(self, *keys: str) -> None: ...
    def incr(self, key: str) -> int: ...
    def rate_hit(self, key: str, limit: int, window: float = 60.0) -> int: ...


class MemoryKV:
    """Single-process implementation. Correct for one worker only."""

    def __init__(self) -> None:
        self._data: dict[str, tuple[str, float | None]] = {}
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _live(self, key: str) -> str | None:
        item = self._data.get(key)
        if item is None:
            return None
        value, exp = item
        if exp is not None and exp <= time.monotonic():
            del self._data[key]
            return None
        return value

    def get(self, key):
        with self._lock:
            return self._live(key)

    def set(self, key, value, ttl=None):
        with self._lock:
            self._data[key] = (value, time.monotonic() + ttl if ttl else None)

    def setnx(self, key, value, ttl):
        with self._lock:
            if self._live(key) is not None:
                return False
            self._data[key] = (value, time.monotonic() + ttl)
            return True

    def delete(self, *keys):
        with self._lock:
            for k in keys:
                self._data.pop(k, None)

    def incr(self, key):
        with self._lock:
            n = int(self._live(key) or 0) + 1
            exp = self._data[key][1] if key in self._data else None
            self._data[key] = (str(n), exp)
            return n

    def rate_hit(self, key, limit, window=60.0):
        now = time.monotonic()
        with self._lock:
            q = [t for t in self._hits.get(key, []) if now - t < window]
            if len(q) >= limit:
                self._hits[key] = q
                return int(window - (now - q[0])) + 1
            q.append(now)
            self._hits[key] = q
            return 0


class RedisKV:
    """Redis implementation; sliding-window rate limit via a sorted set inside MULTI/EXEC."""

    def __init__(self, client) -> None:
        import redis
        self.r = client
        self._err = redis.RedisError

    def get(self, key):
        try:
            return self.r.get(key)
        except self._err as exc:
            log.warning("redis get failed: %s", exc)
            return None

    def set(self, key, value, ttl=None):
        try:
            self.r.set(key, value, ex=ttl)
        except self._err as exc:
            log.warning("redis set failed: %s", exc)

    def setnx(self, key, value, ttl):
        try:
            return bool(self.r.set(key, value, nx=True, ex=ttl))
        except self._err as exc:
            log.warning("redis setnx failed: %s", exc)
            return True

    def delete(self, *keys):
        try:
            if keys:
                self.r.delete(*keys)
        except self._err as exc:
            log.warning("redis delete failed: %s", exc)

    def incr(self, key):
        try:
            return int(self.r.incr(key))
        except self._err as exc:
            log.warning("redis incr failed: %s", exc)
            return int(time.time() * 1000)  # unique-enough value: forces cache invalidation

    def rate_hit(self, key, limit, window=60.0):
        now = time.time()
        member = f"{now}:{uuid.uuid4().hex[:8]}"
        try:
            pipe = self.r.pipeline(transaction=True)
            pipe.zremrangebyscore(key, 0, now - window)
            pipe.zadd(key, {member: now})
            pipe.zcard(key)
            pipe.expire(key, int(window) + 1)
            _, _, count, _ = pipe.execute()
            if count > limit:
                self.r.zrem(key, member)
                oldest = self.r.zrange(key, 0, 0, withscores=True)
                age = now - oldest[0][1] if oldest else 0
                return max(int(window - age) + 1, 1)
            return 0
        except self._err as exc:
            log.warning("redis rate limit unavailable, failing open: %s", exc)
            return 0


_fake_server = None


def make_redis(decode_responses: bool):
    """Raw Redis client for the configured REDIS_URL, or None when Redis is not configured.

    REDIS_URL=fakeredis:// uses an in-memory fake (tests/dev only).
    """
    global _fake_server
    url = get_settings().redis_url
    if not url:
        return None
    if url.startswith("fakeredis"):
        import fakeredis
        _fake_server = _fake_server or fakeredis.FakeServer()
        return fakeredis.FakeStrictRedis(server=_fake_server, decode_responses=decode_responses)
    import redis
    return redis.Redis.from_url(url, decode_responses=decode_responses, socket_timeout=2, socket_connect_timeout=2)


@lru_cache
def get_kv() -> KV:
    client = make_redis(decode_responses=True)
    return RedisKV(client) if client is not None else MemoryKV()
