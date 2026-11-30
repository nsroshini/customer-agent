from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.models import AuditLog, User
from app.models.types import RoleName
from app.schemas.audit import AuditLogOut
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
