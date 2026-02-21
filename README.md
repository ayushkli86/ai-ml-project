# DocuMind

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

DocuMind is a document storage and question-answering service. It accepts PDF files, extracts their text, indexes the content, and answers questions using relevant passages from the uploaded documents.

## How it works

```text
PDF
 └─► Text extraction / OCR
      └─► Page-aware chunks
           └─► Embeddings ──► ChromaDB

Question
 └─► Vector search + BM25
      └─► Reciprocal Rank Fusion
           └─► Optional cross-encoder
                └─► Answer with source pages
```

## Features

- PDF upload, text extraction and OCR for scanned pages.
- Page-aware chunking and persistent vector storage.
- Dense vector search combined with BM25 keyword search.
- Reciprocal Rank Fusion (RRF), with optional cross-encoder reranking.
- Answers linked to source filenames and page numbers.
- Streaming answers through Server-Sent Events.
- User accounts, JWT access and refresh tokens, role and scope checks.
- Document ownership checks on listing, retrieval and search.
- Background processing, retry support and optional signed webhooks.
- PostgreSQL or SQLite for application data.
- Ollama and Anthropic options for answer generation; Ollama or hash embeddings.

## Requirements

For the Docker setup:

- Linux host with Docker Engine and the Docker Compose plugin.
- Ollama installed and running on the host.
- The models configured in `.env` downloaded in Ollama.

The default models are:

- Embeddings: `nomic-embed-text`
- Answer model: `qwen3:4b`

Pull them before starting the service:

```bash
ollama pull nomic-embed-text
ollama pull qwen3:4b
```

For OCR, the Docker image installs Tesseract and English language data. Other OCR languages need their matching Tesseract language package and an appropriate `OCR_LANG` value.

## Run with Docker Compose

The Compose setup is the recommended way to run the application locally. It starts the API and PostgreSQL and connects to the Ollama service already running on the Linux host.

1. Create the local environment file:

   ```bash
   cp .env.example .env
   ```

2. Generate secrets:

   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

   Put the generated value in `JWT_SECRET` in `.env`. Set a separate strong value for `POSTGRES_PASSWORD`. Do not commit `.env`.

3. Start the services:

   ```bash
   docker compose -f docker-compose.documind.yml --env-file .env up --build -d
   ```

4. Check the service:

   ```bash
   curl http://127.0.0.1:8768/health
   curl http://127.0.0.1:8768/ready
   ```

Open the application at [http://localhost:8768](http://localhost:8768). The API documentation is at [http://localhost:8768/docs](http://localhost:8768/docs).

### Docker network and storage

- The API uses Linux host networking to reach Ollama at `127.0.0.1:11434`.
- The API binds to `127.0.0.1` on `DOCUMIND_PORT` (default `8768`).
- PostgreSQL is published on `127.0.0.1:5433`.
- Uploaded files and the ChromaDB index are stored in the `documind-data` volume. PostgreSQL data is stored in `pg-data`.
- The API runs as a non-root user and starts with one Uvicorn worker.
- Alembic migrations run before the API starts.

To use a different local API port, set `DOCUMIND_PORT` in `.env` and restart the Compose stack.

Useful commands:

```bash
# View service status
docker compose -f docker-compose.documind.yml ps

# Follow API logs
docker compose -f docker-compose.documind.yml logs -f documind

# Stop the services (volumes are kept)
docker compose -f docker-compose.documind.yml down

# Stop the services and delete their stored data
# Warning: this permanently removes the Compose database and document volumes.
docker compose -f docker-compose.documind.yml down -v
```

## Run without Docker

The application can run locally with SQLite and an embedded ChromaDB store. PostgreSQL is not required for this mode.

Create and activate a virtual environment, then install the application dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-documind.txt
```

Install Tesseract on the host if OCR is needed. On Debian or Ubuntu:

```bash
sudo apt-get update
sudo apt-get install -y tesseract-ocr tesseract-ocr-eng
```

Create the environment file, set a persistent JWT secret, and configure Ollama:

```bash
cp .env.example .env
```

Edit `.env` and set `JWT_SECRET`. Keep Ollama running and make sure the configured models are available. Load the variables and start the API:

```bash
set -a
source .env
set +a
uvicorn documind.main:app --reload
```

The local API listens on [http://localhost:8000](http://localhost:8000). The frontend is served by FastAPI; there is no separate frontend development server.

For a local pipeline that does not call Ollama, set:

```env
EMBEDDING_PROVIDER=hash
LLM_PROVIDER=extractive
```

This mode is useful for development and tests. It uses hash embeddings and extractive answers rather than an LLM-generated response.

## Configuration

Configuration is read from environment variables. Copy `.env.example` to `.env` and change the values needed for your setup.

| Variable | Purpose |
|---|---|
| `JWT_SECRET` | Secret used to sign authentication tokens. Set a persistent random value. |
| `DOCUMIND_DATABASE_URL` | SQLAlchemy database URL. Defaults to SQLite under `DOCUMIND_DATA_DIR`. |
| `DOCUMIND_DATA_DIR` | Directory for uploaded files and local vector data. |
| `DOCUMIND_PORT` | API port in the Docker Compose setup. Default: `8768`. |
| `EMBEDDING_PROVIDER` | `ollama` or `hash`. |
| `EMBEDDING_MODEL` | Ollama embedding model. Default: `nomic-embed-text`. |
| `OLLAMA_URL` | Ollama API URL. Default: `http://localhost:11434`. |
| `LLM_PROVIDER` | `ollama`, `anthropic` or `extractive`. |
| `LLM_MODEL` | Model name used by the selected LLM provider. |
| `ANTHROPIC_API_KEY` | API key when using the Anthropic provider. |
| `CHUNK_SIZE`, `CHUNK_OVERLAP` | Text chunk size and overlap. |
| `TOP_K`, `MIN_SCORE` | Retrieval count and minimum relevance score. |
| `HYBRID_SEARCH` | Enables combined vector and BM25 retrieval. |
| `RERANKER` | Set to `cross-encoder` to enable reranking. Default: `none`. |
| `RERANK_MODEL` | Cross-encoder model name. |
| `MAX_UPLOAD_MB` | Maximum PDF upload size. |
| `MAX_PDF_PAGES` | Maximum pages accepted in a PDF. |
| `MAX_DOCUMENT_CHARS` | Maximum extracted characters per document. |
| `OCR_ENABLED`, `OCR_LANG`, `OCR_MAX_PAGES` | OCR toggle, Tesseract language and page limit. |
| `RATE_LIMIT_PER_MIN` | General request rate limit. |
| `AUTH_RATE_LIMIT_PER_MIN` | Authentication request limit. |
| `REDIS_URL` | Optional Redis connection for shared state and job queue features. |
| `METRICS_TOKEN` | Enables the protected `/metrics` endpoint when set. |
| `WEBHOOK_SECRET` | Secret used to sign webhook requests. Defaults to the JWT secret if unset. |
| `WEBHOOK_ALLOW_PRIVATE` | Allows callbacks to private network addresses. Keep disabled unless required. |

Other settings, including token expiry, Chroma server connection, cache lifetime and request timeouts, are defined in `documind/config.py`.

## API

All protected endpoints require an access token in the header:

```http
Authorization: Bearer <access-token>
```

| Method | Path | Description |
|---|---|---|
| POST | `/auth/register` | Create an account. |
| POST | `/auth/login` | Sign in and receive access and refresh tokens. |
| POST | `/auth/refresh` | Rotate a refresh token. |
| POST | `/auth/logout` | Revoke the refresh-token family. |
| POST | `/oauth/token` | Obtain a token using client credentials. |
| POST | `/clients` | Create an API client (requires permission). |
| GET | `/clients` | List API clients (requires permission). |
| DELETE | `/clients/{client_id}` | Revoke an API client. |
| POST | `/documents` | Upload a PDF for processing. |
| GET | `/documents` | List the signed-in user's documents. |
| GET | `/documents/{doc_id}` | Get document status and details. |
| POST | `/documents/{doc_id}/retry` | Retry a failed document. |
| DELETE | `/documents/{doc_id}` | Delete a document and its stored content. |
| POST | `/query` | Ask a question about the user's documents. |
| POST | `/query/stream` | Stream an answer using Server-Sent Events. |
| WS | `/ws/documents/{doc_id}` | Receive document processing updates. |
| GET | `/admin/stats` | View administrative statistics (admin scope). |
| GET | `/health` | Liveness check. |
| GET | `/ready` | Dependency readiness check. |
| GET | `/metrics` | Prometheus metrics; disabled unless `METRICS_TOKEN` is set. |

See the interactive API documentation at `/docs` for request schemas and response formats.

## Database migrations

Alembic manages schema changes. Docker runs `alembic upgrade head` before starting the API.

For local development, load the same environment variables used by the application, then run:

```bash
set -a
source .env
set +a

alembic upgrade head
alembic check
```

To create a migration after changing SQLAlchemy models:

```bash
alembic revision --autogenerate -m "describe the change"
```

If a database was created earlier using SQLAlchemy `create_all`, back it up and compare its schema with the initial migration before using `alembic stamp head`. Stamping records a migration baseline; it does not create or modify tables.

## Optional Redis and background workers

Without `REDIS_URL`, the application uses its in-process fallbacks. To use Redis-backed shared state and queued document processing, configure `REDIS_URL` and run a worker:

```bash
python -m documind.worker
```

The default Compose file does not start Redis or a worker. Provide a Redis service separately before enabling this mode.

A worker smoke test is available for a disposable Redis database:

```bash
REDIS_URL=redis://127.0.0.1:6379/15 .venv/bin/python scripts/redis_worker_smoke.py
```

Use a test Redis database, not one containing production jobs. The script uses temporary application storage and exercises job retry behavior.

## Optional cross-encoder reranking

Reranking is off by default. It requires PyTorch and downloads the configured model the first time it runs.

For a CPU-only installation:

```bash
pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.2"
pip install -r requirements-rerank.txt
```

For NVIDIA GPUs, install a PyTorch build that matches the installed CUDA driver instead. Then set:

```env
RERANKER=cross-encoder
RERANK_MODEL=cross-encoder/ms-marco-MiniLM-L-6-v2
```

Run the included benchmark with:

```bash
RERANK_MODEL=cross-encoder/ms-marco-MiniLM-L-6-v2 .venv/bin/python scripts/benchmark_reranker.py
```

The benchmark is a small smoke test, not a quality evaluation for a production dataset.

## Tests

Install the development dependencies:

```bash
pip install -r requirements-dev.txt
```

Run the test suite:

```bash
.venv/bin/python -m pytest -q
```

Run syntax and formatting checks:

```bash
.venv/bin/python -m compileall -q documind migrations scripts tests
node --check frontend/app.js
git diff --check
```

The default tests use offline embeddings and extractive answers. Ollama, Redis workers and cross-encoder behavior should also be tested in the corresponding runtime when those services are enabled.

A basic end-to-end smoke test against a running API is available:

```bash
.venv/bin/python scripts/e2e_smoke.py http://127.0.0.1:8768
```

Use a test instance and disposable account when running it.

## Deployment notes

The API and database ports in the Compose setup are bound to loopback. Do not expose PostgreSQL or the API port directly to the internet.

An example Nginx reverse-proxy configuration with HTTPS and streaming support is in `deploy/nginx/documind.conf.example`. It is a template; configure DNS, certificates, firewall rules, backups and monitoring for the host before using it. Validate an Nginx configuration with `nginx -t` before reloading the service.

The application trusts forwarded proxy headers only from loopback. If you put it behind a reverse proxy, keep the API private and ensure the proxy replaces forwarded client-address headers rather than trusting values supplied by clients.

Webhook callbacks are signed with an HMAC header. Callback destinations are checked to prevent requests to local and private addresses by default, and the outbound connection is pinned to the validated address. Keep outbound network restrictions enabled as an additional safeguard.

Back up both PostgreSQL and the document/vector storage volumes. Test restoring the backups periodically.


## License and project policies

DocuMind is released under the [MIT License](LICENSE). Contributions are subject to the [contribution guidelines](CONTRIBUTING.md) and [Code of Conduct](CODE_OF_CONDUCT.md). To report a security issue, follow [SECURITY.md](SECURITY.md). Project changes are tracked in the [changelog](CHANGELOG.md).
