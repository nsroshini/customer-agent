"""Application settings, loaded from environment variables and the repo-root .env file."""

import hmac
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> repo root is three levels above app/
REPO_ROOT = Path(__file__).resolve().parents[3]

# Opt-in answer-quality experiments (Phase 1E); see app/rag/answer.py for what each one does.
# numeric_validation is the default numeric check since the final release; the name is still
# accepted (and ignored) so that existing RAG_EXPERIMENTS values keep working.
RAG_EXPERIMENT_NAMES = frozenset({"citation_check", "numeric_validation", "multi_passage"})
# Rejected or superseded in Phase 1E; reproducible only through evaluation/phase1e_rejected.py.
_REMOVED_RAG_EXPERIMENTS = frozenset(
    {"prompt_v2", "numeric_facts", "unit_numbers", "claim_checks", "conflict_quote"}
)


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
    # Phase 11: serve the built web app (frontend/dist) from FastAPI on the same port.
    serve_frontend: bool = False
    frontend_dist_dir: Path = REPO_ROOT / "frontend" / "dist"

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
    # Dedicated secret for audit-chain and login-source hashes. Required in production (checked
    # by _check_production); in development and tests it falls back to JWT_SECRET_KEY.
    audit_hmac_key: SecretStr | None = Field(default=None, min_length=32)

    @field_validator("audit_hmac_key", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        # `AUDIT_HMAC_KEY=` (as in .env.example) means "not set", not "a 0-character key".
        return None if isinstance(value, str) and not value.strip() else value

    # Password for the synthetic demo accounts created by the seed script (dev only).
    seed_demo_password: SecretStr | None = None

    # --- Local language model ---
    # ollama = local (default; nothing leaves the machine). anthropic / openai = cloud APIs.
    llm_provider: str = Field(default="ollama", pattern="^(ollama|anthropic|openai)$")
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

    # --- Cloud model APIs (LLM_PROVIDER=anthropic or openai; see docs/PROVIDERS.md) ---
    # Keys are optional here: when unset, each SDK looks in the process environment (and the
    # Anthropic SDK also in an `ant auth login` profile).
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-opus-5-5"
    # Thinking depth on current Claude models. Empty = the model's default.
    anthropic_effort: str | None = Field(default="low", pattern="^(low|medium|high|xhigh|max)?$")
    # Retry a safety-declined request on another model inside the same call (supported models).
    anthropic_refusal_fallback: bool = True
    openai_api_key: SecretStr | None = None
    # No default: name the model you want to compare (e.g. OPENAI_MODEL=<model id>).
    openai_model: str | None = None
    # Any OpenAI-compatible server (free options: Ollama's http://127.0.0.1:11434/v1, or a
    # hosted free tier). When set, the chat-completions API is used instead of Responses.
    openai_base_url: str | None = None
    openai_reasoning_effort: str | None = Field(
        default=None, pattern="^(minimal|low|medium|high)?$"
    )
    # Reasoning models spend output tokens before the visible answer; this is the smallest
    # output budget a cloud call gets, whatever the call site asks for.
    llm_cloud_min_output_tokens: int = Field(default=4096, ge=256, le=64000)
    # Override the built-in price table (USD per million tokens), e.g. for OpenAI models.
    llm_price_input_per_mtok: float | None = Field(default=None, ge=0)
    llm_price_output_per_mtok: float | None = Field(default=None, ge=0)

    # --- Observability: Langfuse tracing (off unless both keys are set; docs/OBSERVABILITY.md) ---
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "http://localhost:3000"
    # Send message text, prompts and model output to Langfuse. Only for an instance you control.
    langfuse_capture_content: bool = False
    langfuse_sample_rate: float = Field(default=1.0, ge=0.0, le=1.0)

    @field_validator(
        "chroma_host",
        "langfuse_public_key",
        "langfuse_secret_key",
        "anthropic_effort",
        "openai_reasoning_effort",
        "openai_model",
        "openai_base_url",
        "anthropic_api_key",
        "openai_api_key",
        mode="before",
    )
    @classmethod
    def _blank_optional(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("rag_experiments")
    @classmethod
    def _known_experiments(cls, value: str) -> str:
        names = {n.strip() for n in value.split(",") if n.strip()}
        removed = names & _REMOVED_RAG_EXPERIMENTS
        if removed:
            raise ValueError(
                f"RAG experiments {sorted(removed)} were removed after Phase 1E "
                "(see evaluation/phase1e_rejected.py)"
            )
        unknown = names - RAG_EXPERIMENT_NAMES
        if unknown:
            raise ValueError(f"unknown RAG experiments: {sorted(unknown)}")
        return ",".join(sorted(names))

    def rag_experiment(self, name: str) -> bool:
        """Is the named Phase 1E experiment switched on?"""
        return name in self.rag_experiments.split(",")

    # --- Retrieval-augmented generation (knowledge base) ---
    kb_docs_dir: Path = REPO_ROOT / "data" / "sample_documents"
    kb_upload_dir: Path = REPO_ROOT / "data" / "kb_uploads"  # admin uploads (git-ignored)
    chroma_dir: Path = REPO_ROOT / "data" / "chroma"
    # Set to use a Chroma server (e.g. the docker-compose "chroma" service) instead of the
    # embedded store in chroma_dir. Embeddings are still computed in this process.
    chroma_host: str | None = None
    chroma_port: int = Field(default=8000, ge=1, le=65535)
    chroma_ssl: bool = False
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
    # Ranking mode: semantic (default, unchanged), bm25 or hybrid (RRF of both). The cosine
    # floor and margin above stay the evidence gate in every mode. See docs/ARCHITECTURE.md.
    rag_retrieval_mode: Literal["semantic", "bm25", "hybrid"] = "semantic"
    # bm25/hybrid: candidates taken from each ranker before fusion and the top-k cut.
    rag_candidate_pool: int = Field(default=10, ge=1, le=100)
    rag_rrf_k: int = Field(default=60, ge=1, le=1000)
    # Model-off fallback: "original" quotes the top chunk; "validated" quotes the first chunk
    # that passes the evidence check in app/rag/answer.py, or declines. Thresholds were
    # calibrated on the retrieval_v1 dev split only (docs/EVALUATION.md).
    rag_fallback_mode: Literal["original", "validated"] = "original"
    rag_fallback_min_cosine: float = Field(default=0.50, ge=0.0, le=1.0)
    rag_fallback_min_coverage: float = Field(default=0.35, ge=0.0, le=1.0)
    rag_fallback_min_heading_coverage: float = Field(default=0.50, ge=0.0, le=1.0)
    # Validated fallback, Phase 1D (retrieval_v2 dev). A "Yes."/"No." passage is quoted only if
    # the question has no number the passage lacks and the same negation/restriction words
    # ("not", "without", "only", ...) as the passage's heading.
    rag_fallback_verdict_checks: bool = False
    # A verdict passage whose heading misses rag_fallback_min_heading_coverage may still pass
    # when the heading's embedding is this similar to the question (0 = off) and the heading
    # covers at least rag_fallback_semantic_heading_min_coverage of the question's terms.
    rag_fallback_min_heading_similarity: float = Field(default=0.0, ge=0.0, le=1.0)
    rag_fallback_semantic_heading_min_coverage: float = Field(default=0.25, ge=0.0, le=1.0)
    # Optional Phase 1E answer-quality experiments, off by default: comma-separated names from
    # RAG_EXPERIMENT_NAMES (described in app/rag/answer.py). Unknown names fail at startup.
    rag_experiments: str = ""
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


class ConfigError(RuntimeError):
    """Invalid configuration. The message never contains secret values."""


# A random key has many distinct characters; fewer than this suggests a placeholder.
_MIN_DISTINCT_KEY_CHARS = 10


def _check_production(s: Settings) -> None:
    if s.environment != "production":
        return
    if s.audit_hmac_key is None:
        raise ConfigError(
            "AUDIT_HMAC_KEY is required when ENVIRONMENT=production. There is no fallback to "
            "JWT_SECRET_KEY in production (see SECURITY.md, 'Audit HMAC key')."
        )
    key = s.audit_hmac_key.get_secret_value()
    if hmac.compare_digest(key.encode(), s.jwt_secret_key.get_secret_value().encode()):
        raise ConfigError("AUDIT_HMAC_KEY must be a separate secret, not a copy of JWT_SECRET_KEY.")
    if len(set(key)) < _MIN_DISTINCT_KEY_CHARS:
        raise ConfigError("AUDIT_HMAC_KEY looks like a placeholder. Generate a random key.")


def load_settings(**overrides: Any) -> Settings:
    """Build and check settings. Errors name the setting and the problem, never its value
    (pydantic's own messages include the raw input, which would print secrets to the log)."""
    try:
        settings = Settings(**overrides)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']).upper() or 'SETTINGS'}: {err['msg']}"
            for err in exc.errors(include_input=False, include_url=False)
        )
        raise ConfigError(f"Invalid configuration: {problems}") from None
    _check_production(settings)
    return settings


@lru_cache
def get_settings() -> Settings:
    return load_settings()
