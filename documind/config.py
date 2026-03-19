"""Central configuration, read from environment variables (or a .env file loaded by the shell)."""
import os
import secrets
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, default))


def _float(name: str, default: float) -> float:
    return float(os.getenv(name, default))


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).lower() in ("1", "true", "yes", "on")


def _list(name: str) -> tuple[str, ...]:
    return tuple(x.strip().lower() for x in os.getenv(name, "").split(",") if x.strip())


@dataclass(frozen=True)
class Settings:
    # ---- storage
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("DOCUMIND_DATA_DIR", "./data")))
    database_url: str = field(default_factory=lambda: os.getenv("DOCUMIND_DATABASE_URL", ""))
    auto_create_tables: bool = field(default_factory=lambda: _bool("AUTO_CREATE_TABLES", True))
    redis_url: str = field(default_factory=lambda: os.getenv("REDIS_URL", ""))        # "" => in-process fallbacks
    chroma_host: str = field(default_factory=lambda: os.getenv("CHROMA_HOST", ""))    # "" => embedded persistent client
    chroma_port: int = field(default_factory=lambda: _int("CHROMA_PORT", 8000))

    # ---- auth
    jwt_secret: str = field(default_factory=lambda: os.getenv("JWT_SECRET", ""))
    access_expire_minutes: int = field(default_factory=lambda: _int("ACCESS_EXPIRE_MINUTES", 15))
    refresh_expire_days: int = field(default_factory=lambda: _int("REFRESH_EXPIRE_DAYS", 7))
    admin_emails: tuple[str, ...] = field(default_factory=lambda: _list("ADMIN_EMAILS"))

    # ---- ingestion
    chunk_size: int = field(default_factory=lambda: _int("CHUNK_SIZE", 800))
    chunk_overlap: int = field(default_factory=lambda: _int("CHUNK_OVERLAP", 150))
    max_upload_mb: int = field(default_factory=lambda: _int("MAX_UPLOAD_MB", 20))
    max_pdf_pages: int = field(default_factory=lambda: _int("MAX_PDF_PAGES", 500))
    max_document_chars: int = field(default_factory=lambda: _int("MAX_DOCUMENT_CHARS", 5_000_000))
    ocr_enabled: bool = field(default_factory=lambda: _bool("OCR_ENABLED", True))
    ocr_lang: str = field(default_factory=lambda: os.getenv("OCR_LANG", "eng"))
    ocr_max_pages: int = field(default_factory=lambda: _int("OCR_MAX_PAGES", 50))
    queue_sync: bool = field(default_factory=lambda: _bool("QUEUE_SYNC", False))      # run RQ jobs inline (tests)

    # ---- retrieval
    top_k: int = field(default_factory=lambda: _int("TOP_K", 5))
    # Min cosine similarity for a vector hit to count as relevant. Model-specific: measured on nomic-embed-text,
    # relevant top hits score 0.70-0.75 and unrelated text 0.29-0.46, so 0.55 separates them. The offline hash
    # embedder scores far lower. Tune with MIN_SCORE when you change the embedding model.
    min_score: float = field(default_factory=lambda: _float(
        "MIN_SCORE", 0.55 if os.getenv("EMBEDDING_PROVIDER", "ollama") == "ollama" else 0.15))
    hybrid: bool = field(default_factory=lambda: _bool("HYBRID_SEARCH", True))        # BM25 + vector, fused with RRF
    reranker: str = field(default_factory=lambda: os.getenv("RERANKER", "none"))      # none | cross-encoder
    rerank_model: str = field(default_factory=lambda: os.getenv("RERANK_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2"))
    cache_ttl: int = field(default_factory=lambda: _int("ANSWER_CACHE_TTL", 600))     # seconds; 0 disables

    # ---- providers
    embedding_provider: str = field(default_factory=lambda: os.getenv("EMBEDDING_PROVIDER", "ollama"))
    embedding_model: str = field(default_factory=lambda: os.getenv("EMBEDDING_MODEL", "nomic-embed-text"))
    ollama_url: str = field(default_factory=lambda: os.getenv("OLLAMA_URL", "http://localhost:11434"))
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "ollama"))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "llama3.2"))
    anthropic_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    embed_timeout: float = field(default_factory=lambda: _float("EMBED_TIMEOUT", 60.0))
    llm_timeout: float = field(default_factory=lambda: _float("LLM_TIMEOUT", 120.0))

    # ---- limits
    rate_limit_per_min: int = field(default_factory=lambda: _int("RATE_LIMIT_PER_MIN", 30))
    auth_rate_limit_per_min: int = field(default_factory=lambda: _int("AUTH_RATE_LIMIT_PER_MIN", 10))

    # ---- webhooks
    webhook_secret: str = field(default_factory=lambda: os.getenv("WEBHOOK_SECRET", ""))
    webhook_allow_private: bool = field(default_factory=lambda: _bool("WEBHOOK_ALLOW_PRIVATE", False))
    webhook_timeout: float = field(default_factory=lambda: _float("WEBHOOK_TIMEOUT", 5.0))

    # ---- observability
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))
    metrics_token: str = field(default_factory=lambda: os.getenv("METRICS_TOKEN", ""))  # empty => /metrics disabled


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    (s.data_dir / "uploads").mkdir(exist_ok=True)
    # frozen dataclass: set derived values explicitly
    object.__setattr__(
        s, "database_url",
        s.database_url or f"sqlite:///{(s.data_dir / 'documind.db').resolve()}",
    )
    # Unset JWT_SECRET => ephemeral secret (tokens die on restart, and differ per replica). Set it in production.
    object.__setattr__(s, "jwt_secret", s.jwt_secret or secrets.token_urlsafe(32))
    object.__setattr__(s, "webhook_secret", s.webhook_secret or s.jwt_secret)
    return s
