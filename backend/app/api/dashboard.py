"""Admin dashboard: aggregate numbers only (no message text, no customer details)."""

import statistics
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select

from app.models import AuditLog, Conversation, KBDocument, Message, Order, Role, SupportTicket, User
from app.models.types import MessageSender, RoleName, TicketStatus, utcnow
from app.security.deps import DbSession, require_roles

router = APIRouter(prefix="/api/admin", tags=["admin"])
AdminUser = Annotated[User, Depends(require_roles(RoleName.ADMIN))]
WINDOW_DAYS = 7


class DashboardStats(BaseModel):
    window_days: int
    users_by_role: dict[str, int]
    orders: int
    conversations: int
    chat_turns: int
    intents: dict[str, int]
    intent_sources: dict[str, int]
    latency_ms_median: float | None
    latency_ms_p90: float | None
    tickets_by_status: dict[str, int]
    tickets_by_priority: dict[str, int]
    open_urgent_tickets: int
    escalations: int
    security_events: dict[str, int]
    kb_documents: dict[str, int]


def _counts(db: Any, column: Any, *where: Any) -> dict[str, int]:
    rows = db.execute(select(column, func.count()).where(*where).group_by(column)).all()
    return {str(getattr(k, "value", k)): n for k, n in rows}


@router.get("/stats", response_model=DashboardStats)
def stats(_admin: AdminUser, db: DbSession) -> DashboardStats:
    since = utcnow() - timedelta(days=WINDOW_DAYS)
    recent_assistant = (Message.sender == MessageSender.ASSISTANT, Message.created_at >= since)
    latencies = sorted(
        v for v in db.scalars(select(Message.latency_ms).where(*recent_assistant)) if v is not None
    )
    p90 = latencies[int(0.9 * (len(latencies) - 1))] if latencies else None
    audit_counts = _counts(
        db,
        AuditLog.action,
        AuditLog.created_at >= since,
        AuditLog.action.in_(
            [
                "chat.escalation",
                "chat.injection_suspected",
                "chat.output_blocked",
                "auth.login",
                "order.read",
                "kb.quarantine",
            ]
        ),
    )
    denied = _counts(
        db, AuditLog.action, AuditLog.created_at >= since, AuditLog.outcome == "denied"
    )
    failed_logins = db.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(
            AuditLog.created_at >= since,
            AuditLog.action == "auth.login",
            AuditLog.outcome != "success",
        )
    )
    # The intent source is recorded per turn in the chat.message audit details.
    sources: dict[str, int] = {}
    for details in db.scalars(
        select(AuditLog.details_json).where(
            AuditLog.action == "chat.message", AuditLog.created_at >= since
        )
    ):
        src = (details or {}).get("source") or "none"
        sources[src] = sources.get(src, 0) + 1

    open_states = [TicketStatus.OPEN, TicketStatus.IN_PROGRESS, TicketStatus.WAITING_ON_CUSTOMER]
    return DashboardStats(
        window_days=WINDOW_DAYS,
        users_by_role={
            str(r): n
            for r, n in db.execute(
                select(Role.name, func.count(User.id)).join(User.role).group_by(Role.name)
            ).all()
        },
        orders=db.scalar(select(func.count()).select_from(Order)) or 0,
        conversations=db.scalar(select(func.count()).select_from(Conversation)) or 0,
        chat_turns=len(latencies),
        intents=_counts(db, Message.intent, *recent_assistant),
        intent_sources=sources,
        latency_ms_median=statistics.median(latencies) if latencies else None,
        latency_ms_p90=p90,
        tickets_by_status=_counts(db, SupportTicket.status),
        tickets_by_priority=_counts(
            db, SupportTicket.priority, SupportTicket.status.in_(open_states)
        ),
        open_urgent_tickets=db.scalar(
            select(func.count())
            .select_from(SupportTicket)
            .where(SupportTicket.status.in_(open_states), SupportTicket.priority == "urgent")
        )
        or 0,
        escalations=audit_counts.get("chat.escalation", 0),
        security_events={
            "injection_suspected": audit_counts.get("chat.injection_suspected", 0),
            "output_blocked": audit_counts.get("chat.output_blocked", 0),
            "order_access_denied": denied.get("order.read", 0),
            "failed_logins": failed_logins or 0,
            "kb_quarantined": audit_counts.get("kb.quarantine", 0),
        },
        kb_documents=_counts(db, KBDocument.status),
    )
