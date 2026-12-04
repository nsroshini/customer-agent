"""Application settings, loaded from environment variables and the repo-root .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> repo root is three levels above app/
REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Customer Support Agent"
    environment: str = Field(default="development", pattern="^(development|test|production)$")
    log_level: str = Field(default="INFO", pattern="^(DEBUG|INFO|WARNING|ERROR)$")

    # SQLite file, relative paths are resolved against the repo root.
    database_url: str = f"sqlite:///{(REPO_ROOT / 'data' / 'app.db').as_posix()}"

    # Origins allowed to call the API from a browser (the Vite dev server by default).
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # --- Authentication ---
    # Required, no default: the app refuses to start without a real secret.
    jwt_secret_key: SecretStr = Field(min_length=32)
    jwt_algorithm: str = Field(default="HS256", pattern="^HS(256|384|512)$")
    access_token_minutes: int = Field(default=30, ge=5, le=240)
    # Failures from ONE source (client IP) before that source is locked out of the account.
    max_failed_logins: int = Field(default=5, ge=3, le=20)
    lockout_minutes: int = Field(default=15, ge=1, le=1440)
    # Failures across ALL sources before the account only accepts logins from sources that
    # have signed in successfully before ("protected mode"; see services/auth_service.py).
    account_protect_threshold: int = Field(default=20, ge=5, le=1000)
    # Optional dedicated secret for audit-chain and login-source hashes (else derived from
    # JWT_SECRET_KEY). Set it so that rotating the JWT secret does not break audit verification.
    audit_hmac_key: SecretStr | None = Field(default=None, min_length=32)

    # Password for the synthetic demo accounts created by the seed script (dev only).
    seed_demo_password: SecretStr | None = None

    # --- Local language model ---
    llm_provider: str = Field(default="ollama", pattern="^(ollama)$")
    ollama_base_url: str = "http://127.0.0.1:11434"
    llm_model: str = "qwen3:1.7b"
    llm_timeout_seconds: float = Field(default=90.0, gt=0, le=600)
    llm_num_ctx: int = Field(default=4096, ge=512, le=32768)
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    llm_max_tokens: int = Field(default=512, ge=16, le=4096)
    # How long Ollama keeps the model in memory after the last request (e.g. "10m", "0").
    llm_keep_alive: str = "10m"
    # Force CPU-only inference (num_gpu=0), e.g. if GPU offload misbehaves.
    llm_force_cpu: bool = False

    # --- Retrieval-augmented generation (knowledge base) ---
    kb_docs_dir: Path = REPO_ROOT / "data" / "sample_documents"
    kb_upload_dir: Path = REPO_ROOT / "data" / "kb_uploads"  # admin uploads (git-ignored)
    chroma_dir: Path = REPO_ROOT / "data" / "chroma"
    embedding_model_dir: Path = REPO_ROOT / "data" / "models" / "all-MiniLM-L6-v2"
    kb_collection: str = "knowledge_base"
    rag_top_k: int = Field(default=4, ge=1, le=10)
    # Minimum cosine similarity for a chunk to count as evidence (tuned in Phase 4 benchmark).
    rag_min_score: float = Field(default=0.35, ge=0.0, le=1.0)
    # Keep only chunks scoring within this distance of the best chunk (reduces topic blending).
    rag_score_margin: float = Field(default=0.15, ge=0.0, le=1.0)
    rag_chunk_max_words: int = Field(default=120, ge=30, le=180)
    # Share of an answer's content words that must appear in its cited sources.
    rag_min_grounding: float = Field(default=0.5, ge=0.0, le=1.0)
    kb_max_file_bytes: int = Field(default=1_000_000, ge=1_000)

    # --- Remote services and offline sync (Phase 8) ---
    # The mock shipping + helpdesk service (scripts/run_mock_remote.ps1) listens here.
    remote_base_url: str = "http://127.0.0.1:8100"
    remote_timeout_seconds: float = Field(default=3.0, gt=0, le=30)
    # How long a connectivity result is trusted before probing again.
    connectivity_ttl_seconds: float = Field(default=15.0, ge=1, le=600)
    # Background outbox worker (disabled in tests; they call the sync functions directly).
    sync_worker_enabled: bool = True
    sync_interval_seconds: float = Field(default=30.0, ge=5, le=3600)
    sync_max_attempts: int = Field(default=8, ge=1, le=50)
    # An item stuck "in progress" longer than this (e.g. crash mid-send) is retried.
    sync_lease_seconds: int = Field(default=300, ge=30, le=86400)
    mock_remote_data_dir: Path = REPO_ROOT / "data" / "mock_remote"

    # --- HTTP hardening (Phase 9) ---
    # Largest accepted request body (bytes); KB uploads get kb_max_file_bytes plus overhead.
    max_request_bytes: int = Field(default=65_536, ge=4_096, le=10_000_000)
    # Per-IP / per-user request limits (app/security/ratelimit.py). Never disable in production.
    rate_limit_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
