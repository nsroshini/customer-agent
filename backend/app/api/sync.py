"""Connectivity status (any signed-in user) and the sync queue (admins), Phase 8."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from app.integrations.remote import RemoteServices, get_remote_services
from app.models import SyncOutbox, User
from app.models.types import OutboxStatus, RoleName
from app.security.deps import CurrentUser, DbSession, require_roles
from app.security.ratelimit import per_user
from app.sync import outbox

router = APIRouter(tags=["sync"])
AdminUser = Annotated[User, Depends(require_roles(RoleName.ADMIN))]
Remote = Annotated[RemoteServices | None, Depends(get_remote_services)]


class ConnectivityOut(BaseModel):
    online: bool
    last_change: str | None
    pending_sync: int


class SyncItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    operation: str
    idempotency_key: str
    status: OutboxStatus
    attempts: int
    next_attempt_at: datetime
    last_error: str | None
    created_at: datetime
    updated_at: datetime


class SyncOverview(BaseModel):
    counts: dict[str, int]
    items: list[SyncItemOut]


def _pending(db: DbSession) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(SyncOutbox)
            .where(SyncOutbox.status.in_([OutboxStatus.PENDING, OutboxStatus.IN_PROGRESS]))
        )
        or 0
    )


@router.get("/api/connectivity", response_model=ConnectivityOut)
def connectivity(_user: CurrentUser, db: DbSession, remote: Remote) -> ConnectivityOut:
    online = bool(remote and remote.monitor.is_online())  # cached; probes at most once per TTL
    last_change = remote.monitor.snapshot()["last_change"] if remote else None
    return ConnectivityOut(online=online, last_change=last_change, pending_sync=_pending(db))


@router.get("/api/admin/sync", response_model=SyncOverview)
def sync_overview(
    _admin: AdminUser,
    db: DbSession,
    status_filter: Annotated[OutboxStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> SyncOverview:
    rows = db.execute(select(SyncOutbox.status, func.count()).group_by(SyncOutbox.status)).all()
    counts = {s.value: 0 for s in OutboxStatus} | {s.value: n for s, n in rows}
    stmt = select(SyncOutbox).order_by(SyncOutbox.id.desc()).limit(limit)
    if status_filter is not None:
        stmt = stmt.where(SyncOutbox.status == status_filter)
    items = [SyncItemOut.model_validate(i) for i in db.scalars(stmt)]
    return SyncOverview(counts=counts, items=items)


@router.post("/api/admin/sync/run", dependencies=per_user("sync_run"))
def sync_now(_admin: AdminUser, db: DbSession, remote: Remote) -> dict[str, Any]:
    if remote is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Remote services are disabled")
    # An admin pressing "Sync now" has usually just fixed something: re-check instead of trusting
    # an "offline" result cached from the last failure (rate-limited, so this cannot be abused).
    remote.monitor.is_online(force=True)
    report = outbox.run_once(db, remote)
    return {k: v for k, v in report.__dict__.items() if k != "errors"}


@router.post("/api/admin/sync/{item_id}/retry", response_model=SyncItemOut)
def retry(item_id: Annotated[int, Path(ge=1)], admin: AdminUser, db: DbSession) -> SyncItemOut:
    item = outbox.retry_item(db, item_id, actor_user_id=admin.id)
    if item is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Only failed or conflicting items can be retried"
        )
    return SyncItemOut.model_validate(item)
