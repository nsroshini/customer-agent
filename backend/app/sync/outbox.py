"""Persistent outbox: local changes that must reach a remote service, sent when online.

Guarantees:
- Durable: an item is written in the same DB transaction as the ticket it describes, so a
  ticket can never exist without its sync item (and survives restarts).
- Idempotent: every attempt sends the same Idempotency-Key, so a retry after a lost response
  (or a crash between "remote accepted" and "marked done") cannot create a duplicate remotely.
- Nothing is lost silently: items are never deleted. After `sync_max_attempts` retryable
  failures an item becomes FAILED; a 4xx becomes FAILED at once; a 409 becomes CONFLICT. All
  stay visible to admins (dashboard + /api/admin/sync) and can be retried by hand.
- Crash-safe: an item left IN_PROGRESS longer than `sync_lease_seconds` is put back to PENDING.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.integrations.remote import (
    RemoteConflictError,
    RemoteRejectedError,
    RemoteServices,
    RemoteUnavailableError,
)
from app.models import Order, SupportTicket, SyncOutbox
from app.models.types import OutboxStatus, SyncState, utcnow
from app.security import audit

logger = logging.getLogger(__name__)

OP_CREATE_TICKET = "helpdesk.create_ticket"
MAX_BACKOFF_SECONDS = 3600


def ticket_payload(db: Session, ticket: SupportTicket) -> dict[str, Any]:
    order_number = (
        db.scalar(select(Order.order_number).where(Order.id == ticket.order_id))
        if ticket.order_id
        else None
    )
    # Data minimisation: an opaque customer reference, no email or name.
    return {
        "ticket_number": ticket.ticket_number,
        "category": ticket.category,
        "priority": ticket.priority.value,
        "summary": ticket.summary[:4000],
        "order_number": order_number,
        "customer_ref": f"user-{ticket.user_id}",
        "created_at": (ticket.created_at or utcnow()).isoformat(),
    }


def enqueue_ticket(db: Session, ticket: SupportTicket) -> SyncOutbox:
    """Queue a new ticket for the helpdesk. The caller commits (same transaction as the ticket)."""
    item = SyncOutbox(
        operation=OP_CREATE_TICKET,
        payload_json=ticket_payload(db, ticket),
        idempotency_key=f"ticket:{ticket.ticket_number}",
        status=OutboxStatus.PENDING,
        attempts=0,
        next_attempt_at=utcnow(),
    )
    ticket.sync_state = SyncState.PENDING
    db.add(item)
    return item


def backoff_seconds(attempts: int) -> int:
    return min(30 * 2 ** max(attempts - 1, 0), MAX_BACKOFF_SECONDS)  # 30s, 1m, 2m, 4m ... 1h


@dataclass
class SyncReport:
    online: bool
    recovered: int = 0
    sent: int = 0
    retry_later: int = 0
    failed: int = 0
    conflicts: int = 0
    errors: list[str] = field(default_factory=list)


def _ticket_for(db: Session, item: SyncOutbox) -> SupportTicket | None:
    number = (item.payload_json or {}).get("ticket_number")
    return db.scalar(select(SupportTicket).where(SupportTicket.ticket_number == number))


def recover_stale(db: Session, now: datetime, settings: Settings) -> int:
    cutoff = now - timedelta(seconds=settings.sync_lease_seconds)
    result = db.execute(
        update(SyncOutbox)
        .where(SyncOutbox.status == OutboxStatus.IN_PROGRESS, SyncOutbox.updated_at < cutoff)
        .values(status=OutboxStatus.PENDING, next_attempt_at=now, updated_at=now)
    )
    db.commit()
    if result.rowcount:
        logger.warning("sync: recovered %d interrupted item(s)", result.rowcount)
    return result.rowcount


def _send(remote: RemoteServices, item: SyncOutbox) -> str:
    if item.operation == OP_CREATE_TICKET:
        return remote.create_helpdesk_ticket(item.payload_json, item.idempotency_key)
    raise RemoteRejectedError(f"unknown operation {item.operation}")


def _finish(
    db: Session,
    item: SyncOutbox,
    status: OutboxStatus,
    sync_state: SyncState,
    error: str | None,
    now: datetime,
) -> None:
    item.status = status
    item.last_error = error
    item.updated_at = now
    ticket = _ticket_for(db, item)
    if ticket is not None:
        ticket.sync_state = sync_state
    audit.record(
        db,
        "sync.item",
        "success" if status is OutboxStatus.DONE else "failure",
        resource_type="sync_outbox",
        resource_id=item.id,
        details={
            "operation": item.operation,
            "status": status.value,
            "attempts": item.attempts,
            "error": error,
        },
    )


def run_once(
    db: Session,
    remote: RemoteServices,
    *,
    now: datetime | None = None,
    limit: int = 20,
    settings: Settings | None = None,
) -> SyncReport:
    s = settings or get_settings()
    now = now or utcnow()
    recovered = recover_stale(db, now, s)
    if not remote.monitor.is_online():
        return SyncReport(online=False, recovered=recovered)  # no attempts are used up offline

    report = SyncReport(online=True, recovered=recovered)
    due = db.scalars(
        select(SyncOutbox.id)
        .where(SyncOutbox.status == OutboxStatus.PENDING, SyncOutbox.next_attempt_at <= now)
        .order_by(SyncOutbox.id)
        .limit(limit)
    ).all()
    for item_id in due:
        # Claim atomically: only one worker (or request) can move PENDING -> IN_PROGRESS.
        claimed = db.execute(
            update(SyncOutbox)
            .where(SyncOutbox.id == item_id, SyncOutbox.status == OutboxStatus.PENDING)
            .values(status=OutboxStatus.IN_PROGRESS, updated_at=now)
        ).rowcount
        db.commit()
        if not claimed:
            continue
        item = db.get(SyncOutbox, item_id)
        db.refresh(item)
        item.attempts += 1
        try:
            remote_id = _send(remote, item)
        except RemoteUnavailableError as exc:
            error = str(exc)[:500]
            if item.attempts >= s.sync_max_attempts:
                _finish(db, item, OutboxStatus.FAILED, SyncState.FAILED, error, now)
                report.failed += 1
            else:
                item.status = OutboxStatus.PENDING
                item.next_attempt_at = now + timedelta(seconds=backoff_seconds(item.attempts))
                item.last_error = error
                item.updated_at = now
                db.commit()
                report.retry_later += 1
            report.errors.append(error)
            if not remote.monitor.is_online():
                break  # the service went away: stop instead of hammering it
            continue
        except RemoteConflictError as exc:
            _finish(db, item, OutboxStatus.CONFLICT, SyncState.CONFLICT, str(exc), now)
            report.conflicts += 1
            continue
        except RemoteRejectedError as exc:
            _finish(db, item, OutboxStatus.FAILED, SyncState.FAILED, str(exc), now)
            report.failed += 1
            continue
        except Exception as exc:  # unexpected: keep the item, retry later, never drop it
            logger.exception("sync: unexpected error for item %s", item.id)
            item.status = OutboxStatus.PENDING
            item.next_attempt_at = now + timedelta(seconds=backoff_seconds(item.attempts))
            item.last_error = type(exc).__name__
            item.updated_at = now
            db.commit()
            report.retry_later += 1
            continue

        ticket = _ticket_for(db, item)
        if ticket is not None:
            ticket.remote_id = remote_id
        _finish(db, item, OutboxStatus.DONE, SyncState.SYNCED, None, now)
        report.sent += 1
    return report


def retry_item(db: Session, item_id: int, *, actor_user_id: int) -> SyncOutbox | None:
    """Admin action: put a FAILED or CONFLICT item back in the queue."""
    item = db.get(SyncOutbox, item_id)
    if item is None or item.status not in (OutboxStatus.FAILED, OutboxStatus.CONFLICT):
        return None
    item.status = OutboxStatus.PENDING
    item.attempts = 0
    item.next_attempt_at = utcnow()
    ticket = _ticket_for(db, item)
    if ticket is not None:
        ticket.sync_state = SyncState.PENDING
    audit.record(
        db,
        "sync.retry",
        "success",
        actor_user_id=actor_user_id,
        resource_type="sync_outbox",
        resource_id=item.id,
    )
    return item
