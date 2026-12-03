"""Support ticket creation with deterministic priority rules and duplicate prevention."""

import enum
import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Order, SupportTicket, User
from app.models.types import SyncState, TicketPriority, TicketStatus
from app.security import audit
from app.sync import outbox


class TicketCategory(enum.StrEnum):
    SAFETY_CONCERN = "safety_concern"  # self-harm or threats of violence (Phase 6)
    FRAUD_REPORT = "fraud_report"
    ACCOUNT_SECURITY = "account_security"
    LEGAL_COMPLAINT = "legal_complaint"  # legal threats (Phase 6)
    REFUND_REQUEST = "refund_request"
    ORDER_ISSUE = "order_issue"  # delayed/lost parcel, wrong item, ...
    RETURN_REQUEST = "return_request"
    WARRANTY_CLAIM = "warranty_claim"
    HUMAN_REQUEST = "human_request"
    GENERAL = "general"


# Matches customer_service_guidelines.md: fraud and account security are handled first.
PRIORITY_BY_CATEGORY = {
    TicketCategory.SAFETY_CONCERN: TicketPriority.URGENT,
    TicketCategory.FRAUD_REPORT: TicketPriority.URGENT,
    TicketCategory.ACCOUNT_SECURITY: TicketPriority.URGENT,
    TicketCategory.LEGAL_COMPLAINT: TicketPriority.HIGH,
    TicketCategory.REFUND_REQUEST: TicketPriority.HIGH,
    TicketCategory.ORDER_ISSUE: TicketPriority.HIGH,
    TicketCategory.RETURN_REQUEST: TicketPriority.MEDIUM,
    TicketCategory.WARRANTY_CLAIM: TicketPriority.MEDIUM,
    TicketCategory.HUMAN_REQUEST: TicketPriority.MEDIUM,
    TicketCategory.GENERAL: TicketPriority.LOW,
}


OPEN_STATUSES = (TicketStatus.OPEN, TicketStatus.IN_PROGRESS, TicketStatus.WAITING_ON_CUSTOMER)


class TicketConflictError(Exception):
    """The idempotency key is already used by another user's ticket."""


def ticket_priority(category: TicketCategory) -> TicketPriority:
    return PRIORITY_BY_CATEGORY[category]


def create_ticket(
    db: Session,
    user: User,
    *,
    category: TicketCategory,
    summary: str,
    order: Order | None = None,
    conversation_id: int | None = None,
    escalation_reason: str | None = None,
    idempotency_key: str | None = None,
) -> tuple[SupportTicket, bool]:
    """Returns (ticket, created). Retrying with the same idempotency key returns the original
    ticket instead of creating a duplicate. `order` must already be ownership-checked."""
    key = idempotency_key or uuid.uuid4().hex
    existing = db.scalar(select(SupportTicket).where(SupportTicket.idempotency_key == key))
    if existing is not None:
        if existing.user_id != user.id:
            raise TicketConflictError
        return existing, False
    if order is not None:
        # One open ticket per customer, order and category, even across conversations
        # (Phase 7 finding: three chats about the same return made three tickets).
        duplicate = db.scalar(
            select(SupportTicket).where(
                SupportTicket.user_id == user.id,
                SupportTicket.order_id == order.id,
                SupportTicket.category == category.value,
                SupportTicket.status.in_(OPEN_STATUSES),
            )
        )
        if duplicate is not None:
            return duplicate, False

    ticket = SupportTicket(
        ticket_number=f"TKT-{secrets.token_hex(4).upper()}",
        user_id=user.id,
        order_id=order.id if order else None,
        conversation_id=conversation_id,
        category=category.value,
        priority=ticket_priority(category),
        status=TicketStatus.OPEN,
        summary=summary,
        escalation_reason=escalation_reason,
        idempotency_key=key,
        sync_state=SyncState.LOCAL_ONLY,  # set to PENDING by enqueue_ticket below
    )
    db.add(ticket)
    try:
        db.flush()
    except IntegrityError:  # concurrent request with the same key won the race
        db.rollback()
        existing = db.scalar(select(SupportTicket).where(SupportTicket.idempotency_key == key))
        if existing is None or existing.user_id != user.id:
            raise TicketConflictError from None
        return existing, False

    # Same transaction as the ticket: it cannot exist locally without its sync item.
    outbox.enqueue_ticket(db, ticket)
    audit.record(
        db,
        "ticket.create",
        "success",
        actor_user_id=user.id,
        resource_type="ticket",
        resource_id=ticket.ticket_number,
        details={
            "category": category.value,
            "priority": ticket.priority.value,
            "order": order.order_number if order else None,
        },
    )
    return ticket, True
