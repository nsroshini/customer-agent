"""Model abstraction layer. The rest of the app imports only from here."""

from app.llm.base import (
    ChatMessage,
    ChatResult,
    LLMError,
    LLMHealth,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
    ModelProvider,
)
from app.llm.factory import get_llm

__all__ = [
    "ChatMessage",
    "ChatResult",
    "LLMError",
    "LLMHealth",
    "LLMResponseError",
    "LLMTimeoutError",
    "LLMUnavailableError",
    "ModelProvider",
    "get_llm",
]
