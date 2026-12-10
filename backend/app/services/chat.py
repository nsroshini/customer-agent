"""Chat turns: conversation ownership, follow-up state, running the agent, persistence.

Follow-up state (e.g. "waiting for an order number", "offered a ticket") is saved as a
{"pending": {...}} entry in the assistant message's tools_json, so no schema change is needed
and a conversation can be resumed after a restart.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.graph import AgentContext, SupportAgent
from app.agent.guards import check_input
from app.agent.replies import SAFE_FALLBACK_ERROR
from app.integrations.remote import RemoteServices
from app.models import Conversation, Message, User
from app.models.types import MessageSender, utcnow
from app.observability import get_tracer
from app.security import audit

logger = logging.getLogger(__name__)
HISTORY_WINDOW = 10


class ConversationNotFoundError(Exception):
    """Missing, or owned by someone else (the caller cannot tell which)."""


@dataclass
class ChatOutcome:
    conversation_id: int
    reply: str
    intent: str
    confidence: float
    intent_source: str
    risk_level: str
    escalated: bool
    sources: list[dict[str, Any]] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    ticket: dict[str, Any] | None = None
    latency_ms: int = 0


def get_own_conversation(db: Session, user: User, conversation_id: int) -> Conversation:
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.user_id != user.id:
        raise ConversationNotFoundError
    return conv


def _follow_up_state(db: Session, conv_id: int) -> tuple[dict[str, Any] | None, int]:
    recent = db.scalars(
        select(Message)
        .where(Message.conversation_id == conv_id, Message.sender == MessageSender.ASSISTANT)
        .order_by(Message.id.desc())
        .limit(HISTORY_WINDOW)
    ).all()
    pending = None
    if recent:
        for entry in recent[0].tools_json or []:
            if isinstance(entry, dict) and isinstance(entry.get("pending"), dict):
                pending = entry["pending"]
    failed = 0
    for msg in recent:
        if msg.intent != "unclear":
            break
        failed += 1
    return pending, failed


def handle_message(
    db: Session,
    user: User,
    agent: SupportAgent,
    message: str,
    conversation_id: int | None = None,
    remote: RemoteServices | None = None,
) -> ChatOutcome:
    tracer = get_tracer()
    with tracer.span("chat.turn", as_type="agent", input=tracer.content(message)) as span:
        outcome = _handle_message(db, user, agent, message, conversation_id, remote)
        span.update(
            output=tracer.content(outcome.reply),
            metadata={
                "conversation_id": outcome.conversation_id,
                "role": user.role_name.value,
                "intent": outcome.intent,
                "intent_source": outcome.intent_source,
                "risk": outcome.risk_level,
                "escalated": outcome.escalated,
                "tools": outcome.tools,
                "sources": [s.get("source") for s in outcome.sources if isinstance(s, dict)],
                "latency_ms": outcome.latency_ms,
            },
        )
        return outcome


def _handle_message(
    db: Session,
    user: User,
    agent: SupportAgent,
    message: str,
    conversation_id: int | None,
    remote: RemoteServices | None,
) -> ChatOutcome:
    started = time.perf_counter()
    if conversation_id is not None:
        conv = get_own_conversation(db, user, conversation_id)
    else:
        title = check_input(message).text[:60] or "New conversation"
        conv = Conversation(user_id=user.id, title=title)
        db.add(conv)
        db.commit()

    pending, failed_turns = _follow_up_state(db, conv.id)
    context = AgentContext(
        db=db,
        user=user,
        conversation_id=conv.id,
        pending=pending,
        failed_turns=failed_turns,
        remote=remote,
    )
    try:
        state = agent.run(message, context)
        error = False
    except Exception:  # the customer gets a safe reply; details stay in the server log
        logger.exception("agent failed (conversation %s)", conv.id)
        db.rollback()
        state = {
            "message": check_input(message).text,
            "reply": SAFE_FALLBACK_ERROR,
            "intent": "error",
            "confidence": 0.0,
            "intent_source": "none",
            "risk": {"level": "low", "escalate": False},
            "tool_calls": [],
        }
        error = True

    latency_ms = int((time.perf_counter() - started) * 1000)
    calls = state.get("tool_calls", [])
    tools_json: list[dict[str, Any]] = list(calls)
    if state.get("pending"):
        tools_json.append({"pending": state["pending"]})

    db.add(Message(conversation_id=conv.id, sender=MessageSender.USER, content=state["message"]))
    db.add(
        Message(
            conversation_id=conv.id,
            sender=MessageSender.ASSISTANT,
            content=state["reply"],
            intent=state["intent"][:40],
            sources_json=state.get("sources") or None,
            tools_json=tools_json or None,
            latency_ms=latency_ms,
        )
    )
    conv.updated_at = utcnow()
    risk = state.get("risk", {})
    # Message text is not logged or audited (privacy); only metadata.
    audit.record(
        db,
        "chat.message",
        "failure" if error else "success",
        actor_user_id=user.id,
        resource_type="conversation",
        resource_id=conv.id,
        details={
            "intent": state["intent"],
            "source": state.get("intent_source"),
            "risk": risk.get("level"),
            "tools": [c["tool"] for c in calls],
            "flags": state.get("input_flags", []) + state.get("output_flags", []),
        },
    )
    logger.info(
        "chat turn conv=%s intent=%s source=%s risk=%s latency_ms=%d",
        conv.id,
        state["intent"],
        state.get("intent_source"),
        risk.get("level"),
        latency_ms,
    )
    return ChatOutcome(
        conversation_id=conv.id,
        reply=state["reply"],
        intent=state["intent"],
        confidence=state.get("confidence", 0.0),
        intent_source=state.get("intent_source", "none"),
        risk_level=risk.get("level", "low"),
        escalated=bool(risk.get("escalate")),
        sources=state.get("sources") or [],
        tools=[c["tool"] for c in calls],
        ticket=state.get("ticket"),
        latency_ms=latency_ms,
    )
