"""Outbound webhooks with signed callbacks and DNS-pinned SSRF protection.

Callback URLs are user-supplied. Only HTTP(S) is allowed, credentials are rejected,
and DNS answers must be globally routable unless WEBHOOK_ALLOW_PRIVATE is explicitly
enabled for a trusted network. Each delivery resolves the hostname once and pins
the TCP connection to one of those validated addresses while retaining the original
hostname for HTTP Host and TLS certificate/SNI verification. Redirects are disabled.
Network egress policy is still recommended as defence in depth.
"""
import hashlib
import hmac
import httpcore
import httpx
import ipaddress
import json
import logging
import socket
import time
import uuid
from urllib.parse import urlparse

from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from documind import obs
from documind.config import get_settings

log = logging.getLogger("documind.webhooks")


def _parse_callback_url(url: str):
    try:
        parsed = urlparse(url)
        hostname = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise ValueError("callback_url is malformed or contains an invalid port") from exc

    if parsed.scheme not in ("http", "https") or not hostname:
        raise ValueError("callback_url must be an http(s) URL")
    if parsed.username or parsed.password:
        raise ValueError("callback_url must not contain credentials")
    if any(ord(char) < 32 for char in url):
        raise ValueError("callback_url contains invalid control characters")
    return parsed, hostname, port


def _resolve_callback_addresses(hostname: str, port: int, allow_private: bool) -> list[str]:
    try:
        infos = socket.getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError("callback_url host does not resolve") from exc

    addresses: list[str] = []
    for info in infos:
        try:
            address = ipaddress.ip_address(info[4][0])
        except ValueError as exc:
            raise ValueError("callback_url resolved to an invalid IP address") from exc
        if not allow_private and not address.is_global:
            raise ValueError("callback_url must resolve only to globally routable addresses")
        normalized = str(address)
        if normalized not in addresses:
            addresses.append(normalized)

    if not addresses:
        raise ValueError("callback_url host has no usable address")
    return addresses


def validate_callback_url(url: str) -> None:
    """Raises ValueError with a user-safe message if the URL must not be called."""
    _, hostname, port = _parse_callback_url(url)
    _resolve_callback_addresses(hostname, port, get_settings().webhook_allow_private)


class _PinnedDNSBackend(httpcore.SyncBackend):
    """Connect only to an IP already resolved and validated for this request."""

    def __init__(self, hostname: str, addresses: list[str]) -> None:
        self.hostname = hostname.lower().rstrip(".")
        self.addresses = addresses

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        if host.lower().rstrip(".") != self.hostname:
            raise httpcore.ConnectError("webhook attempted to connect to an unexpected host")
        last_error = None
        for address in self.addresses:
            try:
                # The HTTP origin remains the hostname; only the TCP destination is pinned.
                # httpcore therefore still verifies TLS against the original hostname.
                return super().connect_tcp(
                    address, port, timeout=timeout,
                    local_address=local_address, socket_options=socket_options,
                )
            except httpcore.NetworkError as exc:
                last_error = exc
        if last_error is not None:
            raise last_error
        raise httpcore.ConnectError("webhook host did not resolve to a usable address")


def sign(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500 or exc.response.status_code == 429
    return isinstance(exc, httpx.TransportError)


@retry(retry=retry_if_exception(_retryable), stop=stop_after_attempt(4),
       wait=wait_exponential(multiplier=0.5, max=8), reraise=True)
def _post(url: str, body: bytes, headers: dict, timeout: float) -> None:
    parsed, hostname, port = _parse_callback_url(url)
    addresses = _resolve_callback_addresses(
        hostname, port, get_settings().webhook_allow_private
    )
    backend = _PinnedDNSBackend(hostname, addresses)
    request = httpx.Request("POST", url)
    request_headers = dict(headers)
    request_headers["Host"] = parsed.netloc
    request_headers["Content-Length"] = str(len(body))
    core_request = httpcore.Request(
        "POST", url, headers=request_headers, content=body,
        extensions={"timeout": {
            "connect": timeout, "read": timeout, "write": timeout, "pool": timeout,
        }},
    )
    try:
        with httpcore.ConnectionPool(
            network_backend=backend, max_connections=1,
            max_keepalive_connections=0, retries=0,
        ) as pool:
            core_response = pool.handle_request(core_request)
            try:
                response = httpx.Response(
                    core_response.status, headers=core_response.headers,
                    content=core_response.read(), request=request,
                )
            finally:
                core_response.close()
        response.raise_for_status()
    except (httpcore.NetworkError, httpcore.TimeoutException, httpcore.ProtocolError) as exc:
        raise httpx.TransportError(
            f"webhook transport failed: {type(exc).__name__}", request=request
        ) from exc


def deliver(url: str, event: str, payload: dict) -> bool:
    """Best-effort signed delivery with exponential backoff. Never raises."""
    s = get_settings()
    try:
        validate_callback_url(url)
        body = json.dumps({"event": event, "data": payload}, separators=(",", ":")).encode()
        ts = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "DocuMind-Webhook/1",
            "X-DocuMind-Event": event,
            "X-DocuMind-Delivery": str(uuid.uuid4()),
            "X-DocuMind-Timestamp": ts,
            "X-DocuMind-Signature": sign(s.webhook_secret, ts, body),
        }
        _post(url, body, headers, s.webhook_timeout)
    except Exception as exc:
        obs.WEBHOOKS.labels("failed").inc()
        log.warning("webhook delivery failed: %s", type(exc).__name__)
        return False
    obs.WEBHOOKS.labels("ok").inc()
    return True
