"""Audit logging. The only place that writes AuditLog rows.

Callers must pass already-sanitised details: never passwords, tokens or full emails.
"""

import logging
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.models import AuditLog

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
    logger.info(
        "action=%s outcome=%s actor=%s resource=%s:%s",
        action,
        outcome,
        actor_user_id,
        resource_type,
        resource_id,
    )
