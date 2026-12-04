from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select

from app.models import AuditLog, User
from app.models.types import RoleName
from app.schemas.audit import AuditLogOut
from app.security import audit, audit_chain
from app.security.deps import DbSession, require_roles

router = APIRouter(prefix="/api/admin", tags=["admin"])

AdminUser = Annotated[User, Depends(require_roles(RoleName.ADMIN))]


@router.get("/audit-logs", response_model=list[AuditLogOut])
def list_audit_logs(
    _admin: AdminUser,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    action: Annotated[str | None, Query(max_length=50)] = None,
) -> list[AuditLogOut]:
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    return [AuditLogOut.model_validate(row) for row in db.scalars(stmt)]


class ChainVerification(BaseModel):
    ok: bool
    checked: int
    unsealed: int
    head_seq: int | None
    head_hash: str | None
    problems: list[dict[str, Any]]


@router.get("/audit-logs/verify", response_model=ChainVerification)
def verify_audit_chain(
    admin: AdminUser,
    db: DbSession,
    anchor_seq: Annotated[int | None, Query(ge=1)] = None,
    anchor_hash: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None,
) -> ChainVerification:
    """Recompute the audit hash chain. Pass a previously recorded head (anchor_seq/anchor_hash)
    to also detect removal of the newest rows. Record the returned head somewhere outside this
    database (e.g. a ticket, an email to yourself) to use as the next anchor."""
    audit_chain.seal(db)
    report = audit_chain.verify(db, anchor_seq=anchor_seq, anchor_hash=anchor_hash)
    audit.record(
        db,
        "audit.verify",
        "success" if report.ok else "failure",
        actor_user_id=admin.id,
        details={"checked": report.checked, "problems": len(report.problems)},
    )
    return ChainVerification(**report.__dict__)
