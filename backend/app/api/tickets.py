"""Support tickets: customers see their own; support agents and admins work the queue."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Message, Order, SupportTicket, User
from app.models.types import MessageSender, TicketPriority, TicketStatus
from app.security import audit
from app.security.deps import STAFF_ROLES, CurrentUser, DbSession, require_roles
from app.security.masking import mask_email

router = APIRouter(tags=["tickets"])
StaffUser = Annotated[User, Depends(require_roles(*STAFF_ROLES))]
TicketNumber = Annotated[str, Path(pattern=r"^TKT-[0-9A-F]{8}$")]


class TicketOut(BaseModel):
    ticket_number: str
    category: str
    priority: TicketPriority
    status: TicketStatus
    summary: str
    order_number: str | None
    created_at: datetime
    updated_at: datetime


class StaffTicketOut(TicketOut):
    customer_name: str
    customer_email: str  # masked
    conversation_id: int | None
    assigned_to_name: str | None
    sync_state: str


class TranscriptMessage(BaseModel):
    sender: MessageSender
    content: str
    intent: str | None
    tools: list[dict[str, Any]]
    sources: list[dict[str, Any]]
    latency_ms: int | None
    created_at: datetime


class StaffTicketDetail(StaffTicketOut):
    transcript: list[TranscriptMessage]


class TicketUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: TicketStatus | None = None
    assign_to_me: bool | None = None


def _order_numbers(db: Session, tickets: list[SupportTicket]) -> dict[int, str]:
    ids = {t.order_id for t in tickets if t.order_id}
    if not ids:
        return {}
    return dict(db.execute(select(Order.id, Order.order_number).where(Order.id.in_(ids))).all())


def _ticket_fields(t: SupportTicket, orders: dict[int, str]) -> dict[str, Any]:
    return {
        "ticket_number": t.ticket_number,
        "category": t.category,
        "priority": t.priority,
        "status": t.status,
        "summary": t.summary,
        "order_number": orders.get(t.order_id) if t.order_id else None,
        "created_at": t.created_at,
        "updated_at": t.updated_at,
    }


def _staff_view(db: Session, t: SupportTicket, orders: dict[int, str]) -> dict[str, Any]:
    customer = db.get(User, t.user_id)
    assignee = db.get(User, t.assigned_to) if t.assigned_to else None
    return {
        **_ticket_fields(t, orders),
        "customer_name": customer.full_name if customer else "?",
        "customer_email": mask_email(customer.email) if customer else "?",
        "conversation_id": t.conversation_id,
        "assigned_to_name": assignee.full_name if assignee else None,
        "sync_state": t.sync_state.value,
    }


# Higher priority first, then oldest first: urgent cases are worked in order of arrival.
_PRIORITY_RANK = {
    TicketPriority.URGENT: 0,
    TicketPriority.HIGH: 1,
    TicketPriority.MEDIUM: 2,
    TicketPriority.LOW: 3,
}


@router.get("/api/tickets", response_model=list[TicketOut])
def my_tickets(user: CurrentUser, db: DbSession) -> list[TicketOut]:
    rows = list(
        db.scalars(
            select(SupportTicket)
            .where(SupportTicket.user_id == user.id)
            .order_by(SupportTicket.id.desc())
            .limit(100)
        )
    )
    orders = _order_numbers(db, rows)
    return [TicketOut(**_ticket_fields(t, orders)) for t in rows]


@router.get("/api/staff/tickets", response_model=list[StaffTicketOut])
def ticket_queue(
    _staff: StaffUser,
    db: DbSession,
    status_filter: Annotated[TicketStatus | None, Query(alias="status")] = None,
    priority: TicketPriority | None = None,
    open_only: bool = False,
) -> list[StaffTicketOut]:
    stmt = select(SupportTicket).limit(500)
    if status_filter:
        stmt = stmt.where(SupportTicket.status == status_filter)
    if priority:
        stmt = stmt.where(SupportTicket.priority == priority)
    if open_only:
        stmt = stmt.where(
            SupportTicket.status.in_(
                [TicketStatus.OPEN, TicketStatus.IN_PROGRESS, TicketStatus.WAITING_ON_CUSTOMER]
            )
        )
    rows = sorted(db.scalars(stmt), key=lambda t: (_PRIORITY_RANK[t.priority], t.id))
    orders = _order_numbers(db, rows)
    return [StaffTicketOut(**_staff_view(db, t, orders)) for t in rows]


def _get_ticket(db: Session, number: str) -> SupportTicket:
    ticket = db.scalar(select(SupportTicket).where(SupportTicket.ticket_number == number))
    if ticket is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ticket not found")
    return ticket


def _detail(db: Session, ticket: SupportTicket) -> StaffTicketDetail:
    transcript = []
    if ticket.conversation_id:
        msgs = db.scalars(
            select(Message)
            .where(Message.conversation_id == ticket.conversation_id)
            .order_by(Message.id)
            .limit(200)
        )
        transcript = [
            TranscriptMessage(
                sender=m.sender,
                content=m.content,
                intent=m.intent,
                # Internal follow-up state is not useful to agents; tool calls and sources are.
                tools=[e for e in (m.tools_json or []) if "tool" in e],
                sources=m.sources_json or [],
                latency_ms=m.latency_ms,
                created_at=m.created_at,
            )
            for m in msgs
        ]
    orders = _order_numbers(db, [ticket])
    return StaffTicketDetail(**_staff_view(db, ticket, orders), transcript=transcript)


@router.get("/api/staff/tickets/{ticket_number}", response_model=StaffTicketDetail)
def ticket_detail(
    ticket_number: TicketNumber, staff: StaffUser, db: DbSession
) -> StaffTicketDetail:
    ticket = _get_ticket(db, ticket_number)
    # Reading a transcript is access to customer data: audited.
    audit.record(
        db,
        "ticket.read",
        "success",
        actor_user_id=staff.id,
        resource_type="ticket",
        resource_id=ticket.ticket_number,
    )
    return _detail(db, ticket)


@router.patch("/api/staff/tickets/{ticket_number}", response_model=StaffTicketDetail)
def update_ticket(
    ticket_number: TicketNumber, body: TicketUpdate, staff: StaffUser, db: DbSession
) -> StaffTicketDetail:
    ticket = _get_ticket(db, ticket_number)
    if ticket.status is TicketStatus.CLOSED:
        raise HTTPException(status.HTTP_409_CONFLICT, "Closed tickets cannot be changed")
    changes: dict[str, Any] = {}
    if body.status is not None and body.status is not ticket.status:
        changes["status"] = [ticket.status.value, body.status.value]
        ticket.status = body.status
    if body.assign_to_me and ticket.assigned_to != staff.id:
        changes["assigned_to"] = staff.id
        ticket.assigned_to = staff.id
    if changes:
        audit.record(
            db,
            "ticket.update",
            "success",
            actor_user_id=staff.id,
            resource_type="ticket",
            resource_id=ticket.ticket_number,
            details=changes,
        )
    return _detail(db, ticket)
