"""Health endpoints.

- /api/health        liveness: the process is up (no dependencies touched).
- /api/health/ready  readiness: the process can reach its database.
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
from app.security.deps import STAFF_ROLES, require_roles

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/health", tags=["health"])


class HealthResponse(BaseModel):
    status: str


class ReadinessResponse(BaseModel):
    status: str
    database: str


@router.get("", response_model=HealthResponse)
def liveness() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/ready", response_model=ReadinessResponse)
def readiness(response: Response, db: Annotated[Session, Depends(get_db)]) -> ReadinessResponse:
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        # Details go to the server log only; the client gets a generic message.
        logger.exception("Database readiness check failed")
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadinessResponse(status="unavailable", database="error")
    return ReadinessResponse(status="ok", database="ok")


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
