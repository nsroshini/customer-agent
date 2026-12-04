"""Chat endpoints (customers). The agent itself lives in app.agent."""

import logging
from datetime import datetime
from functools import lru_cache
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.agent.graph import SupportAgent
from app.agent.intents import IntentClassifier
from app.integrations.remote import RemoteServices, get_remote_services
from app.llm import get_llm
from app.models import Conversation, Message, User
from app.models.types import MessageSender, RoleName
from app.rag.embeddings import EmbeddingModelMissingError
from app.rag.store import get_store
from app.security.deps import DbSession, require_roles
from app.security.ratelimit import per_user
from app.services import chat

logger = logging.getLogger(__name__)
router = APIRouter(tags=["chat"])
Customer = Annotated[User, Depends(require_roles(RoleName.CUSTOMER))]


@lru_cache
def get_agent() -> SupportAgent:
    llm = get_llm()
    try:
        store = get_store()
    except EmbeddingModelMissingError:
        # Degraded mode: no policy answers and no embedding-based intent matching.
        logger.exception("Knowledge base unavailable; the agent runs without it")
        store = None
    classifier = IntentClassifier(store.embedder if store else None, llm)
    return SupportAgent(llm=llm, store=store, classifier=classifier)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: int | None = Field(default=None, ge=1)


class TicketOut(BaseModel):
    ticket_number: str
    category: str
    priority: str
    status: str
    created: bool


class ChatResponse(BaseModel):
    conversation_id: int
    reply: str
    intent: str
    confidence: float
    intent_source: str
    risk_level: str
    escalated: bool
    sources: list[dict[str, Any]]
    tools: list[str]
    ticket: TicketOut | None
    latency_ms: int


@router.post("/api/chat", response_model=ChatResponse, dependencies=per_user("chat"))
def send_message(
    body: ChatRequest,
    user: Customer,
    db: DbSession,
    agent: Annotated[SupportAgent, Depends(get_agent)],
    remote: Annotated[RemoteServices | None, Depends(get_remote_services)],
) -> ChatResponse:
    try:
        out = chat.handle_message(db, user, agent, body.message, body.conversation_id, remote)
    except chat.ConversationNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found") from None
    ticket = TicketOut.model_validate(out.ticket) if out.ticket else None
    return ChatResponse(**{**out.__dict__, "ticket": ticket})


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    status: str
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    sender: MessageSender
    content: str
    sources: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime


@router.get("/api/conversations", response_model=list[ConversationOut])
def list_conversations(user: Customer, db: DbSession) -> list[ConversationOut]:
    rows = db.scalars(
        select(Conversation)
        .where(Conversation.user_id == user.id)
        .order_by(Conversation.updated_at.desc())
        .limit(50)
    )
    return [ConversationOut.model_validate(c) for c in rows]


@router.get("/api/conversations/{conversation_id}/messages", response_model=list[MessageOut])
def list_messages(
    conversation_id: Annotated[int, Path(ge=1)], user: Customer, db: DbSession
) -> list[MessageOut]:
    try:
        conv = chat.get_own_conversation(db, user, conversation_id)
    except chat.ConversationNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found") from None
    rows = db.scalars(
        select(Message).where(Message.conversation_id == conv.id).order_by(Message.id)
    )
    # Internal tool records and follow-up state are not exposed to the customer.
    return [
        MessageOut(
            id=m.id,
            sender=m.sender,
            content=m.content,
            sources=m.sources_json or [],
            created_at=m.created_at,
        )
        for m in rows
    ]
