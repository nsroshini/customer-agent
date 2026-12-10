"""Controlled tool execution: the only way the agent (Phase 6) can touch business data.

Safety model:
- Explicit allowlist. Unknown tool names are rejected; there is no generic SQL/query tool.
- Arguments are validated by a Pydantic model with extra="forbid". Identity (who is asking)
  is never an argument: it comes from the authenticated ToolContext, so a model cannot ask
  for "user_id=2".
- Each tool lists the roles allowed to call it. Ownership checks happen inside the tools via
  services.order_access.
- Errors are turned into fixed, safe messages. Exception text never reaches the caller.
- Every call is audited as tool.<name>.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.models import User
from app.models.types import RoleName, utcnow
from app.observability import get_tracer
from app.security import audit

if TYPE_CHECKING:
    from app.integrations.remote import RemoteServices

logger = logging.getLogger(__name__)


@dataclass
class ToolContext:
    db: Session
    user: User  # authenticated caller; the role is re-read from the DB on every request
    now: datetime = field(default_factory=utcnow)
    conversation_id: int | None = None  # set by the chat service, never by the model
    remote: "RemoteServices | None" = None  # live carrier lookups; None = stored data only


@dataclass
class ToolResult:
    ok: bool
    data: dict[str, Any] | None = None
    error_code: str | None = None
    message: str | None = None


class ToolError(Exception):
    """Expected failure with a message that is safe to show the customer."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(code)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args_model: type[BaseModel]
    handler: Callable[[ToolContext, Any], dict[str, Any]]
    allowed_roles: frozenset[RoleName]


SAFE_MESSAGES = {
    "unknown_tool": "That action is not available.",
    "forbidden": "You are not allowed to perform this action.",
    "invalid_arguments": "Some details were missing or invalid.",
    "internal_error": "Something went wrong. Please try again or ask for a human agent.",
}


def _validation_summary(exc: ValidationError) -> list[dict[str, str]]:
    # Field names and error types only: never echo the rejected input back.
    return [
        {"field": ".".join(str(p) for p in e["loc"]) or "_", "error": e["type"]}
        for e in exc.errors()
    ]


def execute_tool(tools: dict[str, Tool], name: str, raw_args: Any, ctx: ToolContext) -> ToolResult:
    tracer = get_tracer()
    label = name if isinstance(name, str) and name in tools else "unknown"
    with tracer.span(f"tool.{label}", as_type="tool") as span:
        result = _execute_tool(tools, name, raw_args, ctx)
        span.update(
            metadata={"ok": result.ok, "error_code": result.error_code},
            output=tracer.content(result.data),
        )
        return result


def _execute_tool(tools: dict[str, Tool], name: str, raw_args: Any, ctx: ToolContext) -> ToolResult:
    tool = tools.get(name) if isinstance(name, str) else None
    audit_name = f"tool.{name}" if tool else "tool.unknown"

    def finish(
        result: ToolResult, outcome: str, details: dict[str, Any] | None = None
    ) -> ToolResult:
        try:
            audit.record(
                ctx.db,
                audit_name,
                outcome,
                actor_user_id=ctx.user.id,
                resource_type="tool",
                resource_id=name if tool else None,
                details=details,
            )
        except Exception:  # auditing must not turn a result into a crash
            logger.exception("audit write failed for %s", audit_name)
            ctx.db.rollback()
        return result

    if tool is None:
        return finish(
            ToolResult(False, error_code="unknown_tool", message=SAFE_MESSAGES["unknown_tool"]),
            "failure",
            {"reason": "unknown_tool"},
        )
    if ctx.user.role_name not in tool.allowed_roles:
        return finish(
            ToolResult(False, error_code="forbidden", message=SAFE_MESSAGES["forbidden"]),
            "denied",
            {"reason": "role"},
        )
    try:
        args = tool.args_model.model_validate(raw_args if raw_args is not None else {})
    except ValidationError as exc:
        return finish(
            ToolResult(
                False,
                data={"errors": _validation_summary(exc)},
                error_code="invalid_arguments",
                message=SAFE_MESSAGES["invalid_arguments"],
            ),
            "failure",
            {"reason": "invalid_arguments"},
        )
    try:
        data = tool.handler(ctx, args)
    except ToolError as exc:
        return finish(
            ToolResult(False, error_code=exc.code, message=exc.message),
            "failure",
            {"reason": exc.code},
        )
    except Exception:
        logger.exception("tool %s failed", name)
        ctx.db.rollback()
        return finish(
            ToolResult(False, error_code="internal_error", message=SAFE_MESSAGES["internal_error"]),
            "failure",
            {"reason": "internal_error"},
        )
    return finish(ToolResult(True, data=data), "success")
