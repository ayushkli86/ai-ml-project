"""DocuMind API: auth (JWT + refresh rotation + OAuth2 client credentials + scopes), PDF ingestion,
and cited, streaming question answering."""
import asyncio
import hashlib
import hmac
import json
import logging
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import (BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response,
                     UploadFile, WebSocket, status)
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from documind import __version__, jobs, obs, rag, webhooks
from documind.config import get_settings
from documind.db import ApiClient, Document, User, get_db, get_sessionmaker
from documind.kv import get_kv, make_redis
from documind.security import (USER_SCOPES, Principal, client_credentials_token, decode_access_token, guard,
                               hash_password, issue_token_pair, new_client_secret, revoke_family,
                               rotate_refresh_token, verify_password_or_dummy)
from documind.vectorstore import get_vectorstore

log = logging.getLogger("documind")


@asynccontextmanager
async def lifespan(_: FastAPI):
    obs.setup_logging(get_settings().log_level)
    get_sessionmaker()  # create tables
    get_vectorstore()   # open the vector DB early so misconfiguration fails at startup
    yield


app = FastAPI(title="DocuMind", version=__version__, lifespan=lifespan)
app.add_middleware(obs.ObservabilityMiddleware)


# ---------- schemas ----------
class Credentials(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=255)
    password: str = Field(min_length=8, max_length=128)


class RefreshIn(BaseModel):
    refresh_token: str


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str | None = None
    token_type: str = "bearer"
    expires_in: int | None = None
    scope: str | None = None


class DocumentOut(BaseModel):
    id: str
    filename: str
    pages: int
    chunks: int
    status: str
    error: str | None = None

    model_config = {"from_attributes": True}


class QueryIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    document_ids: list[str] | None = None


class ClientCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = ["documents:read", "query"]


# ---------- system ----------
@app.get("/health")
def health():
    """Liveness: the process is up."""
    return {"status": "ok", "version": __version__}


@app.get("/ready")
def ready(response: Response):
    """Readiness: dependencies reachable. Use this for load-balancer / orchestrator checks."""
    checks: dict[str, str] = {}
    try:
        with get_sessionmaker()() as db:
            db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error: {type(exc).__name__}"
    try:
        get_vectorstore().client.heartbeat()
        checks["vector_store"] = "ok"
    except Exception as exc:
        checks["vector_store"] = f"error: {type(exc).__name__}"
    if get_settings().redis_url:
        try:
            make_redis(decode_responses=True).ping()
            checks["redis"] = "ok"
        except Exception as exc:
            checks["redis"] = f"error: {type(exc).__name__}"
    healthy = all(v == "ok" for v in checks.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if healthy else "degraded", "checks": checks}


@app.get("/metrics", include_in_schema=False)
def metrics(authorization: str | None = Header(default=None)):
    token = get_settings().metrics_token
    if not token:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "metrics endpoint is disabled")
    if not hmac.compare_digest(authorization or "", f"Bearer {token}"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "metrics token required")
    body, content_type = obs.metrics_payload()
    return Response(body, media_type=content_type)


# ---------- auth ----------
def _limit_auth(request: Request, identity: str | None = None) -> None:
    """Rate-limit unauthenticated credential/token endpoints by peer IP and optional identity.

    Uses the ASGI peer address; Uvicorn may replace it from forwarded headers only when the sender is in its explicit trusted-proxy allowlist.
    The edge proxy must overwrite forwarded client-IP headers, not append user-supplied values.
    """
    limit = get_settings().auth_rate_limit_per_min
    peer = request.client.host if request.client else "unknown"
    keys = [f"auth:ip:{peer}"]
    if identity:
        digest = hashlib.sha256(identity.strip().lower().encode()).hexdigest()
        keys.append(f"auth:identity:{digest}")
    for key in keys:
        retry = get_kv().rate_hit(key, limit)
        if retry:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "too many authentication requests",
                                headers={"Retry-After": str(retry)})


@app.post("/auth/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def register(body: Credentials, request: Request, db: Session = Depends(get_db)):
    email = body.email.lower()
    _limit_auth(request, email)
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "email already registered")
    role = "admin" if email in get_settings().admin_emails else "user"
    user = User(email=email, password_hash=hash_password(body.password), role=role)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "email already registered")
    return issue_token_pair(db, user)


@app.post("/auth/login", response_model=TokenOut)
def login(body: Credentials, request: Request, db: Session = Depends(get_db)):
    _limit_auth(request, body.email)
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not verify_password_or_dummy(body.password, user.password_hash if user else None):
        obs.AUTH_EVENTS.labels("login_failed").inc()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "incorrect email or password")
    return issue_token_pair(db, user)


@app.post("/auth/refresh", response_model=TokenOut)
def refresh(body: RefreshIn, request: Request, db: Session = Depends(get_db)):
    """Single-use refresh tokens: every call returns a new pair. Replaying an old one revokes the whole session."""
    _limit_auth(request)
    return rotate_refresh_token(db, body.refresh_token)


@app.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(body: RefreshIn, request: Request, db: Session = Depends(get_db)):
    _limit_auth(request)
    revoke_family(db, body.refresh_token)


@app.post("/oauth/token", response_model=TokenOut)
def oauth_token(request: Request, grant_type: str = Form(...), client_id: str = Form(...),
                client_secret: str = Form(...), scope: str | None = Form(default=None),
                db: Session = Depends(get_db)):
    """OAuth2 client-credentials grant for machine-to-machine access."""
    _limit_auth(request, client_id)
    if grant_type != "client_credentials":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "unsupported_grant_type")
    return client_credentials_token(db, client_id, client_secret, scope)


@app.post("/clients", status_code=status.HTTP_201_CREATED)
def create_client(body: ClientCreate, p: Principal = Depends(guard("clients:manage")), db: Session = Depends(get_db)):
    """Create an API client. The secret is shown once. Clients can never hold `clients:manage` or `admin`."""
    allowed = set(USER_SCOPES) - {"clients:manage"}
    bad = set(body.scopes) - allowed
    if bad or not body.scopes:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"scopes must be a non-empty subset of {sorted(allowed)}")
    secret = new_client_secret()
    client = ApiClient(owner_id=p.id, name=body.name, secret_hash=hash_password(secret), scopes=" ".join(sorted(set(body.scopes))))
    db.add(client)
    db.commit()
    return {"client_id": client.client_id, "client_secret": secret, "name": client.name, "scopes": client.scopes.split()}


@app.get("/clients")
def list_clients(p: Principal = Depends(guard("clients:manage")), db: Session = Depends(get_db)):
    rows = db.scalars(select(ApiClient).where(ApiClient.owner_id == p.id, ApiClient.revoked.is_(False))).all()
    return [{"client_id": c.client_id, "name": c.name, "scopes": c.scopes.split()} for c in rows]


@app.delete("/clients/{client_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_client(client_id: str, p: Principal = Depends(guard("clients:manage")), db: Session = Depends(get_db)):
    client = db.get(ApiClient, client_id)
    if not client or client.owner_id != p.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "client not found")
    client.revoked = True
    db.commit()


# ---------- ingestion ----------
IDEMPOTENCY_TTL = 24 * 3600
_IDEM_KEY = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


def _upload_path(doc_id: str) -> Path:
    return get_settings().data_dir / "uploads" / f"{doc_id}.pdf"


def _dispatch(background: BackgroundTasks, doc: Document, owner_id: int, db: Session) -> None:
    path = str(_upload_path(doc.id))
    try:
        if not jobs.enqueue(doc.id, owner_id, path, doc.filename):
            background.add_task(jobs.ingest_document, doc.id, owner_id, path, doc.filename)
    except Exception as exc:  # queue unreachable: fail visibly instead of leaving the document "processing" forever
        log.exception("could not enqueue ingestion")
        doc.status, doc.error = "failed", f"could not enqueue ingestion job: {type(exc).__name__}"
        db.commit()


@app.post("/documents", response_model=DocumentOut, status_code=status.HTTP_202_ACCEPTED)
async def upload_document(
    response: Response,
    background: BackgroundTasks,
    file: UploadFile = File(...),
    callback_url: str | None = Form(default=None),
    idempotency_key: str | None = Header(default=None),
    p: Principal = Depends(guard("documents:write")),
    db: Session = Depends(get_db),
):
    """Upload a PDF. Processing is asynchronous: poll GET /documents/{id}, open the WebSocket, or pass a
    `callback_url` to receive a signed webhook. Send an `Idempotency-Key` header to make retries safe."""
    s, kv = get_settings(), get_kv()
    if idempotency_key is not None and not _IDEM_KEY.match(idempotency_key):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Idempotency-Key must be 8-128 chars of [A-Za-z0-9._:-]")
    if callback_url:
        try:
            await run_in_threadpool(webhooks.validate_callback_url, callback_url)
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))

    filename = Path(file.filename or "document.pdf").name
    max_bytes = s.max_upload_mb * 1024 * 1024
    doc_id = str(uuid.uuid4())
    dest = _upload_path(doc_id)
    idem_kv_key = f"idem:{p.id}:{idempotency_key}" if idempotency_key else None
    reserved = created = False
    try:
        sha, size, head = hashlib.sha256(), 0, b""
        with dest.open("wb") as out:
            while block := await file.read(1024 * 1024):
                head = head or block[:5]
                size += len(block)
                if size > max_bytes:
                    raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"file exceeds {s.max_upload_mb} MB")
                sha.update(block)
                out.write(block)
        if head != b"%PDF-":
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "only PDF files are accepted")
        digest = sha.hexdigest()

        if idem_kv_key:
            if not kv.setnx(idem_kv_key, json.dumps({"sha": digest, "doc_id": None}), IDEMPOTENCY_TTL):
                prior = json.loads(kv.get(idem_kv_key) or "{}")
                if prior.get("sha") != digest:
                    raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Idempotency-Key was already used with a different file")
                if not prior.get("doc_id"):
                    raise HTTPException(status.HTTP_409_CONFLICT, "a request with this Idempotency-Key is still in progress")
                existing = db.get(Document, prior["doc_id"])
                if existing:
                    dest.unlink(missing_ok=True)
                    response.headers["Idempotent-Replay"] = "true"
                    return existing
            else:
                reserved = True

        dup = db.scalar(select(Document).where(Document.owner_id == p.id, Document.sha256 == digest,
                                               Document.status != "failed"))
        if dup:
            dest.unlink(missing_ok=True)
            if idem_kv_key:
                kv.set(idem_kv_key, json.dumps({"sha": digest, "doc_id": dup.id}), ttl=IDEMPOTENCY_TTL)
            return dup

        doc = Document(id=doc_id, owner_id=p.id, filename=filename, sha256=digest, status="processing",
                       callback_url=callback_url)
        db.add(doc)
        db.commit()
        if idem_kv_key:
            kv.set(idem_kv_key, json.dumps({"sha": digest, "doc_id": doc.id}), ttl=IDEMPOTENCY_TTL)
        created = True
        _dispatch(background, doc, p.id, db)
        return doc
    except BaseException:
        if not created:  # nothing was recorded: remove the partial file and free the idempotency key for a retry
            dest.unlink(missing_ok=True)
            if idem_kv_key and reserved:
                kv.delete(idem_kv_key)
        raise


def _owned_doc(db: Session, p: Principal, doc_id: str) -> Document:
    doc = db.get(Document, doc_id)
    if not doc or doc.owner_id != p.id:  # same 404 for "missing" and "not yours": no existence leak
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    return doc


@app.get("/documents", response_model=list[DocumentOut])
def list_documents(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                   p: Principal = Depends(guard("documents:read")), db: Session = Depends(get_db)):
    q = select(Document).where(Document.owner_id == p.id).order_by(Document.created_at.desc()).limit(limit).offset(offset)
    return db.scalars(q).all()


@app.get("/documents/{doc_id}", response_model=DocumentOut)
def get_document(doc_id: str, p: Principal = Depends(guard("documents:read")), db: Session = Depends(get_db)):
    return _owned_doc(db, p, doc_id)


@app.post("/documents/{doc_id}/retry", response_model=DocumentOut, status_code=status.HTTP_202_ACCEPTED)
def retry_document(doc_id: str, background: BackgroundTasks, p: Principal = Depends(guard("documents:write")),
                   db: Session = Depends(get_db)):
    doc = _owned_doc(db, p, doc_id)
    if doc.status != "failed":
        raise HTTPException(status.HTTP_409_CONFLICT, "only failed documents can be retried")
    if not _upload_path(doc.id).exists():
        raise HTTPException(status.HTTP_410_GONE, "original file is no longer stored; upload it again")
    doc.status, doc.error = "processing", None
    db.commit()
    _dispatch(background, doc, p.id, db)
    return doc


@app.delete("/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(doc_id: str, p: Principal = Depends(guard("documents:write")), db: Session = Depends(get_db)):
    doc = _owned_doc(db, p, doc_id)
    get_vectorstore().delete_document(p.id, doc.id)
    db.delete(doc)
    db.commit()
    _upload_path(doc_id).unlink(missing_ok=True)


@app.websocket("/ws/documents/{doc_id}")
async def document_status_ws(ws: WebSocket, doc_id: str, token: str = Query(...)):
    """Pushes ingestion status changes until the document is ready/failed. Browsers cannot set headers on a
    WebSocket handshake, so the access token travels in the query string (keep tokens short-lived; redact logs)."""
    await ws.accept()

    def snapshot() -> dict | None:
        with get_sessionmaker()() as db:
            try:
                p = decode_access_token(token, db)
            except HTTPException:
                return {"error": "unauthorized"}
            if "documents:read" not in p.scopes:
                return {"error": "forbidden"}
            doc = db.get(Document, doc_id)
            if not doc or doc.owner_id != p.id:
                return {"error": "not found"}
            return {"id": doc.id, "status": doc.status, "pages": doc.pages, "chunks": doc.chunks, "error": doc.error}

    last = None
    for _ in range(1200):  # ~10 minutes at 0.5 s
        snap = await run_in_threadpool(snapshot)
        if "error" in snap and "status" not in snap:
            await ws.send_json(snap)
            await ws.close(code=1008)
            return
        if snap != last:
            await ws.send_json(snap)
            last = snap
        if snap["status"] in ("ready", "failed"):
            await ws.close()
            return
        await asyncio.sleep(0.5)
    await ws.close(code=1001)


# ---------- question answering ----------
def _validate_scope(db: Session, p: Principal, doc_ids: list[str] | None) -> None:
    if doc_ids:
        owned = set(db.scalars(select(Document.id).where(Document.owner_id == p.id, Document.id.in_(doc_ids))))
        if owned != set(doc_ids):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")


@app.post("/query")
def query(body: QueryIn, p: Principal = Depends(guard("query")), db: Session = Depends(get_db)):
    _validate_scope(db, p, body.document_ids)
    return rag.answer(p.id, body.question, body.document_ids)


@app.post("/query/stream")
def query_stream(body: QueryIn, p: Principal = Depends(guard("query")), db: Session = Depends(get_db)):
    """Server-Sent Events: one `sources` event (citations), many `token` events, then `done`."""
    _validate_scope(db, p, body.document_ids)

    def sse():
        for ev in rag.answer_events(p.id, body.question, body.document_ids):
            yield f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n"

    return StreamingResponse(sse(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- admin ----------
@app.get("/admin/stats")
def admin_stats(_: Principal = Depends(guard("admin")), db: Session = Depends(get_db)):
    by_status = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
    return {"users": db.scalar(select(func.count()).select_from(User)), "documents": by_status}


# Serve the lightweight same-origin web frontend after all API routes.
_frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
if _frontend_dir.is_dir():
    app.mount("/", StaticFiles(directory=_frontend_dir, html=True), name="frontend")
