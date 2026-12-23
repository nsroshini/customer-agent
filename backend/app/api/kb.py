"""Knowledge-base endpoints: direct RAG questions, and admin document management."""

import logging
import re
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Path, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.core.config import get_settings
from app.llm import ModelProvider, get_llm
from app.models import KBDocument, User
from app.models.types import KBDocumentStatus, RoleName
from app.rag.answer import answer_question
from app.rag.embeddings import EmbeddingModelMissingError
from app.rag.ingest import ALLOWED_SUFFIXES, ingest_file
from app.rag.store import KnowledgeStore, VectorStoreUnavailableError, get_store
from app.security import audit
from app.security.deps import CurrentUser, DbSession, require_roles
from app.security.ratelimit import per_user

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


@router.post("/api/kb/ask", response_model=AskResponse, dependencies=per_user("kb_ask"))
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
    created_at: datetime


@router.get("/api/admin/kb/documents", response_model=list[KBDocumentOut])
def list_documents(
    _admin: Annotated[User, Depends(require_roles(RoleName.ADMIN))],
    db: DbSession,
) -> list[KBDocumentOut]:
    rows = db.scalars(select(KBDocument).order_by(KBDocument.filename))
    return [KBDocumentOut.model_validate(r) for r in rows]


AdminUser = Annotated[User, Depends(require_roles(RoleName.ADMIN))]
_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")


class UploadResult(BaseModel):
    filename: str
    status: str  # indexed | replaced | unchanged | quarantined
    chunks: int
    reasons: list[str]


def _safe_filename(name: str | None) -> str:
    # Reject anything unusual (paths, dot-files, odd characters) instead of "fixing" it.
    base = name or ""
    if not _SAFE_NAME.fullmatch(base) or ".." in base:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid file name")
    if not any(base.lower().endswith(s) for s in ALLOWED_SUFFIXES):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Only .md and .txt files are allowed")
    return base


@router.post(
    "/api/admin/kb/documents",
    response_model=UploadResult,
    status_code=201,
    dependencies=per_user("kb_upload"),
)
def upload_document(
    admin: AdminUser,
    db: DbSession,
    store: Annotated[KnowledgeStore, Depends(get_kb_store)],
    file: Annotated[UploadFile, File()],
) -> UploadResult:
    settings = get_settings()
    filename = _safe_filename(file.filename)
    data = file.file.read(settings.kb_max_file_bytes + 1)
    if len(data) > settings.kb_max_file_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "File too large")
    # Stage under the real name (ingestion keys documents by filename), then keep a copy.
    staging = settings.kb_upload_dir / ".incoming"
    staging.mkdir(parents=True, exist_ok=True)
    tmp = staging / filename
    tmp.write_bytes(data)
    try:
        result = ingest_file(db, store, tmp, uploaded_by=admin.id)
    except VectorStoreUnavailableError:
        tmp.unlink(missing_ok=True)
        raise  # 503, see app.main
    except Exception:
        logger.exception("KB upload failed for %s", filename)
        tmp.unlink(missing_ok=True)
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Indexing failed") from None
    if result.status == "rejected":
        tmp.unlink(missing_ok=True)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "; ".join(result.reasons) or "Rejected")
    tmp.replace(settings.kb_upload_dir / filename)
    return UploadResult(
        filename=filename, status=result.status, chunks=result.chunks, reasons=result.reasons
    )


@router.delete("/api/admin/kb/documents/{doc_id}", status_code=204)
def delete_document(
    doc_id: Annotated[int, Path(ge=1)],
    admin: AdminUser,
    db: DbSession,
    store: Annotated[KnowledgeStore, Depends(get_kb_store)],
) -> None:
    doc = db.get(KBDocument, doc_id)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    store.delete_document(doc.id)
    filename = doc.filename
    db.delete(doc)
    db.flush()
    others = db.scalar(select(KBDocument.id).where(KBDocument.filename == filename))
    if others is None and _SAFE_NAME.fullmatch(filename):
        (get_settings().kb_upload_dir / filename).unlink(missing_ok=True)  # uploaded copy, if any
    audit.record(
        db,
        "kb.delete",
        "success",
        actor_user_id=admin.id,
        resource_type="kb_document",
        resource_id=doc_id,
        details={"filename": filename},
    )
