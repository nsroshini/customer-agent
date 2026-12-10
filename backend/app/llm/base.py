"""Provider-independent interface for language models.

Application code depends on `ModelProvider`, never on Ollama or a specific model, so the
model (or the runtime) can be replaced by writing one new provider class.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal, TypeVar

from pydantic import BaseModel

Role = Literal["system", "user", "assistant"]
T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class ChatMessage:
    role: Role
    content: str


@dataclass(frozen=True)
class ChatResult:
    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_ms: float = 0.0
    load_ms: float = 0.0
    tokens_per_second: float | None = None
    # API charge for this call in USD; 0.0 for a local model, None when the price is unknown.
    cost_usd: float | None = None
    provider: str = ""


@dataclass(frozen=True)
class LLMHealth:
    available: bool
    model: str
    model_installed: bool = False
    model_loaded: bool = False
    gpu_fraction: float | None = None  # share of the loaded model resident in VRAM (0..1)
    detail: str | None = None
    extra: dict[str, object] = field(default_factory=dict)


class LLMError(Exception):
    """Base class. Messages are safe to log but are never shown to end users."""


class LLMUnavailableError(LLMError):
    """The model runtime cannot be reached or the model is missing."""


class LLMTimeoutError(LLMError):
    """The model did not answer within the configured timeout."""


class LLMResponseError(LLMError):
    """The model answered, but not in the required shape (e.g. invalid JSON)."""


class ModelProvider(ABC):
    model_name: str

    @abstractmethod
    def chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> ChatResult:
        """Plain text completion."""

    @abstractmethod
    def structured(
        self,
        messages: list[ChatMessage],
        schema: type[T],
        *,
        max_tokens: int | None = None,
    ) -> tuple[T, ChatResult]:
        """Completion constrained to `schema` and validated with Pydantic.

        Raises LLMResponseError if the model cannot produce valid output.
        """

    @abstractmethod
    def health(self) -> LLMHealth:
        """Cheap check: is the runtime up and is the model installed/loaded? Never raises."""
