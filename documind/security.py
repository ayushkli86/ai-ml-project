"""Auth: password hashing, JWT access/refresh tokens (rotation + reuse detection), scopes/RBAC,
OAuth2 client credentials, and the rate-limit guard."""
import hashlib
import hmac
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import update
from sqlalchemy.orm import Session

from documind import obs
from documind.config import get_settings
from documind.db import ApiClient, RefreshToken, User, get_db
from documind.kv import get_kv

_ITERATIONS = 200_000
bearer = HTTPBearer(auto_error=False)

USER_SCOPES = ("documents:read", "documents:write", "query", "clients:manage")
ADMIN_SCOPES = USER_SCOPES + ("admin",)


# ---------- passwords / secrets ----------
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), _ITERATIONS)
        return hmac.compare_digest(digest.hex(), digest_hex)
    except ValueError:
        return False


_DUMMY_HASH = hash_password("not-a-real-password")


def verify_password_or_dummy(password: str, stored: str | None) -> bool:
    """Always burns one PBKDF2 round so unknown emails and wrong passwords take the same time."""
    return verify_password(password, stored or _DUMMY_HASH) and stored is not None


def scopes_for(user: User) -> tuple[str, ...]:
    return ADMIN_SCOPES if user.role == "admin" else USER_SCOPES


# ---------- token issue ----------
def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_access_token(user: User, scopes: tuple[str, ...] | list[str], client_id: str | None = None) -> str:
    s = get_settings()
    claims = {"sub": str(user.id), "type": "access", "scope": " ".join(scopes), "jti": str(uuid.uuid4()),
              "iat": _now(), "exp": _now() + timedelta(minutes=s.access_expire_minutes)}
    if client_id:
        claims["cid"] = client_id
    return jwt.encode(claims, s.jwt_secret, algorithm="HS256")


def issue_token_pair(db: Session, user: User, family: str | None = None) -> dict:
    """Access token + a fresh refresh token. A new login starts a new family; rotation keeps the family."""
    s = get_settings()
    jti, family = str(uuid.uuid4()), family or str(uuid.uuid4())
    expires = _now() + timedelta(days=s.refresh_expire_days)
    db.add(RefreshToken(jti=jti, family=family, user_id=user.id, expires_at=expires))
    db.commit()
    refresh = jwt.encode({"sub": str(user.id), "type": "refresh", "jti": jti, "family": family, "exp": expires},
                         s.jwt_secret, algorithm="HS256")
    return {"access_token": create_access_token(user, scopes_for(user)), "refresh_token": refresh,
            "token_type": "bearer", "expires_in": s.access_expire_minutes * 60}


def _invalid(detail: str = "invalid or expired token") -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail, headers={"WWW-Authenticate": "Bearer"})


def rotate_refresh_token(db: Session, refresh_jwt: str) -> dict:
    """Exchange a refresh token for a new pair. Each refresh token works exactly once; presenting an
    already-used one means it was stolen or replayed, so the whole family is revoked."""
    try:
        claims = jwt.decode(refresh_jwt, get_settings().jwt_secret, algorithms=["HS256"])
        if claims.get("type") != "refresh":
            raise _invalid()
        jti, family, user_id = claims["jti"], claims["family"], int(claims["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise _invalid()

    # Atomically claim the token: only one concurrent request can flip used False -> True.
    claimed = db.execute(update(RefreshToken)
                         .where(RefreshToken.jti == jti, RefreshToken.used.is_(False), RefreshToken.revoked.is_(False))
                         .values(used=True)).rowcount
    db.commit()
    if claimed != 1:
        db.execute(update(RefreshToken).where(RefreshToken.family == family).values(revoked=True))
        db.commit()
        obs.AUTH_EVENTS.labels("refresh_reuse").inc()
        raise _invalid("refresh token reuse detected; session revoked")
    user = db.get(User, user_id)
    if user is None:
        raise _invalid()
    return issue_token_pair(db, user, family=family)


def revoke_family(db: Session, refresh_jwt: str) -> None:
    try:
        claims = jwt.decode(refresh_jwt, get_settings().jwt_secret, algorithms=["HS256"],
                            options={"verify_exp": False})
        family = claims["family"]
    except (jwt.PyJWTError, KeyError):
        return  # logout is idempotent and never leaks token validity
    db.execute(update(RefreshToken).where(RefreshToken.family == family).values(revoked=True))
    db.commit()


# ---------- OAuth2 client credentials ----------
def new_client_secret() -> str:
    return "dms_" + uuid.uuid4().hex + uuid.uuid4().hex


def client_credentials_token(db: Session, client_id: str, client_secret: str, requested_scope: str | None) -> dict:
    client = db.get(ApiClient, client_id)
    ok = verify_password_or_dummy(client_secret, client.secret_hash if client else None)
    if not client or client.revoked or not ok:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid client credentials",
                            headers={"WWW-Authenticate": "Basic"})
    owner = db.get(User, client.owner_id)
    allowed = set(client.scopes.split()) & set(scopes_for(owner))  # never more than the owner has
    wanted = set(requested_scope.split()) if requested_scope else allowed
    if not wanted <= allowed:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid_scope")
    s = get_settings()
    return {"access_token": create_access_token(owner, sorted(wanted), client_id=client.client_id),
            "token_type": "bearer", "expires_in": s.access_expire_minutes * 60, "scope": " ".join(sorted(wanted))}


# ---------- request guards ----------
@dataclass
class Principal:
    user: User
    scopes: frozenset[str]
    client_id: str | None = None

    @property
    def id(self) -> int:
        return self.user.id


def _principal(creds: HTTPAuthorizationCredentials | None, db: Session) -> Principal:
    if creds is None:
        raise _invalid("missing bearer token")
    try:
        claims = jwt.decode(creds.credentials, get_settings().jwt_secret, algorithms=["HS256"])
        if claims.get("type") != "access":
            raise _invalid()
        user = db.get(User, int(claims["sub"]))
    except (jwt.PyJWTError, KeyError, ValueError):
        raise _invalid()
    if user is None:
        raise _invalid()
    token_scopes = frozenset(claims.get("scope", "").split())
    client_id = claims.get("cid")
    if client_id:
        client = db.get(ApiClient, client_id)
        if client is None or client.revoked or client.owner_id != user.id:
            raise _invalid("API client has been revoked")
        allowed = set(client.scopes.split()) & set(scopes_for(user))
        if not token_scopes <= allowed:
            raise _invalid("API client permissions have changed")
    return Principal(user, token_scopes, client_id)


def guard(*required: str, limited: bool = True):
    """FastAPI dependency factory: authenticate, require every listed scope (403 otherwise), rate limit."""

    def dependency(creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> Principal:
        p = _principal(creds, db)
        missing = [r for r in required if r not in p.scopes]
        if missing:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"missing scope: {' '.join(missing)}")
        if limited:
            retry = get_kv().rate_hit(f"rl:{p.client_id or p.user.id}", get_settings().rate_limit_per_min)
            if retry:
                raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "rate limit exceeded",
                                    headers={"Retry-After": str(retry)})
        return p

    return dependency


def decode_access_token(token: str, db: Session) -> Principal:
    """For WebSockets, where the token comes from the query string rather than an Authorization header."""
    return _principal(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token), db)
