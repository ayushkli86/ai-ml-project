"""Auth: password hashing, JWT access/refresh tokens (rotation + reuse detection), scopes/RBAC,
OAuth2 client credentials, and the rate-limit guard."""
import hashlib
import hmac
import os
import uuid
