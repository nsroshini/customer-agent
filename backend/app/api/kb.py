"""Knowledge-base endpoints. The full chat agent arrives in Phase 6; this exposes RAG directly."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.llm import ModelProvider, get_llm
from app.models import KBDocument, User
from app.models.types import KBDocumentStatus, RoleName
from app.rag.answer import answer_question
from app.rag.embeddings import EmbeddingModelMissingError
from app.rag.store import KnowledgeStore, get_store
from app.security.deps import CurrentUser, DbSession, require_roles

logger = logging.getLogger(__name__)
router = APIRouter(tags=["knowledge-base"])


def get_kb_store() -> KnowledgeStore:
    try:
        return get_store()
    except EmbeddingModelMissingError:
        logger.exception("Knowledge base unavailable")
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Knowledge base unavailable"
        ) from None


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=1000)


class SourceOut(BaseModel):
    title: str
    source: str
    section: str
    score: float


class AskResponse(BaseModel):
    answer: str
    mode: str  # generated | extractive | refused
    sources: list[SourceOut]
    refusal_reason: str | None


@router.post("/api/kb/ask", response_model=AskResponse)
def ask(
    body: AskRequest,
    _user: CurrentUser,
    store: Annotated[KnowledgeStore, Depends(get_kb_store)],
    llm: Annotated[ModelProvider, Depends(get_llm)],
) -> AskResponse:
    result = answer_question(body.question, store=store, llm=llm)
    # Privacy: the question text itself is not logged.
    logger.info(
        "kb.ask mode=%s reason=%s retrieval_ms=%.0f generation_ms=%.0f",
        result.mode,
        result.refusal_reason,
        result.retrieval_ms,
        result.generation_ms,
    )
    return AskResponse(
        answer=result.answer,
        mode=result.mode,
        sources=[
            SourceOut(title=s.title, source=s.source, section=s.section, score=s.score)
            for s in result.sources
        ],
        refusal_reason=result.refusal_reason,
    )


class KBDocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    filename: str
    title: str
    category: str
    status: KBDocumentStatus
    chunk_count: int


@router.get("/api/admin/kb/documents", response_model=list[KBDocumentOut])
def list_documents(
    _admin: Annotated[User, Depends(require_roles(RoleName.ADMIN))],
    db: DbSession,
) -> list[KBDocumentOut]:
    rows = db.scalars(select(KBDocument).order_by(KBDocument.filename))
    return [KBDocumentOut.model_validate(r) for r in rows]
