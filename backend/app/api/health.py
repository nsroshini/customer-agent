"""Health endpoints.

- /api/health        liveness: the process is up (no dependencies touched).
- /api/health/ready  readiness: the database (required: 503 when it fails) and the knowledge
                     base (optional: status "degraded" with 200 when it is unavailable, because
                     orders, refunds, tickets and escalation still work without it).
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.llm import get_llm
from app.models import User
from app.rag.embeddings import EmbeddingModelMissingError
from app.rag.store import VectorStoreUnavailableError, get_store
from app.security.deps import STAFF_ROLES, require_roles

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/health", tags=["health"])


class HealthResponse(BaseModel):
    status: str


class ReadinessResponse(BaseModel):
    status: str  # ok | degraded (knowledge base unavailable) | unavailable (database failed)
    database: str  # ok | error
    knowledge_base: str  # ok | unavailable


@router.get("", response_model=HealthResponse)
def liveness() -> HealthResponse:
    return HealthResponse(status="ok")


def knowledge_base_status() -> str:
    """Knowledge-base state for readiness: "ok" when the vector store answers, "unavailable"
    when the embedding model is missing or the Chroma server cannot be reached (an unreachable
    server is retried at most every RECONNECT_AFTER_SECONDS, so probes do not wait on it)."""
    try:
        get_store().count()
    except (EmbeddingModelMissingError, VectorStoreUnavailableError):
        logger.warning("Readiness: knowledge base unavailable")
        return "unavailable"
    return "ok"


@router.get("/ready", response_model=ReadinessResponse)
def readiness(
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    knowledge_base: Annotated[str, Depends(knowledge_base_status)],
) -> ReadinessResponse:
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        # Details go to the server log only; the client gets a generic message.
        logger.exception("Database readiness check failed")
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadinessResponse(
            status="unavailable", database="error", knowledge_base=knowledge_base
        )
    state = "ok" if knowledge_base == "ok" else "degraded"
    return ReadinessResponse(status=state, database="ok", knowledge_base=knowledge_base)


class LLMHealthResponse(BaseModel):
    available: bool
    model: str
    model_installed: bool
    model_loaded: bool
    gpu_fraction: float | None


@router.get("/llm", response_model=LLMHealthResponse)
def llm_health(
    _staff: Annotated[User, Depends(require_roles(*STAFF_ROLES))],
) -> LLMHealthResponse:
    """Staff only: reveals which model runs and whether it is on the GPU."""
    h = get_llm().health()
    return LLMHealthResponse(
        available=h.available,
        model=h.model,
        model_installed=h.model_installed,
        model_loaded=h.model_loaded,
        gpu_fraction=h.gpu_fraction,
    )
