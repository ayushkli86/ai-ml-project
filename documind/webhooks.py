"""Outbound webhooks with signed callbacks and DNS-pinned SSRF protection.

Callback URLs are user-supplied. Only HTTP(S) is allowed, credentials are rejected,
