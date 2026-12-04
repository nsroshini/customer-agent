"""Audit logging. The only place that writes AuditLog rows.

Callers must pass already-sanitised details: never passwords, tokens or full emails.
"""

import logging
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.models import AuditLog
from app.security import audit_chain

logger = logging.getLogger("audit")

Outcome = Literal["success", "failure", "denied"]


def record(
    db: Session,
    action: str,
    outcome: Outcome,
    *,
    actor_user_id: int | None = None,
    resource_type: str | None = None,
    resource_id: str | int | None = None,
    details: dict[str, Any] | None = None,
    commit: bool = True,
) -> None:
    db.add(
        AuditLog(
            action=action,
            outcome=outcome,
            actor_user_id=actor_user_id,
            resource_type=resource_type,
            resource_id=None if resource_id is None else str(resource_id),
            details_json=details,
        )
    )
    if commit:
        db.commit()
        # Extend the tamper-evident chain now. Rows written with commit=False are sealed by the
        # next committed record or by the background worker. Never fails the caller's request.
        try:
            audit_chain.seal(db)
        except Exception:
            db.rollback()
            logger.exception("audit chain sealing failed; rows stay unsealed until next seal")
    logger.info(
        "action=%s outcome=%s actor=%s resource=%s:%s",
        action,
        outcome,
        actor_user_id,
        resource_type,
        resource_id,
    )
