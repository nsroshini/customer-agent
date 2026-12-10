"""Claude provider, using the official Anthropic SDK.

Differences from the local provider that the rest of the app never sees:
- Current Claude models think before answering and reject `temperature`, so the caller's
  temperature is ignored and `max_tokens` is raised to a floor (LLM_CLOUD_MIN_OUTPUT_TOKENS):
  the call sites ask for 30-300 tokens, which is right for the visible answer but would cut
  a thinking model off mid-thought. How much it thinks is set with ANTHROPIC_EFFORT.
- Structured output uses the API's JSON-schema output format (`messages.parse`), so the
  reply is constrained to the Pydantic schema and validated again by the SDK.
- A safety refusal (stop_reason "refusal") is turned into LLMResponseError. The app already
  treats that like a model failure: a quoted source, a refusal or a ticket, never a guess.
- On models that support it, the server-side refusal fallback is enabled (a declined
  request is retried on another model inside the same call).

Privacy: unlike Ollama, this sends the prompt (the customer's message, and for policy
questions the retrieved document excerpts) to Anthropic. See docs/PROVIDERS.md.
"""

import logging
import time
from typing import Any

import anthropic
from pydantic import ValidationError

from app.llm.base import (
    ChatMessage,
    ChatResult,
    LLMError,
    LLMHealth,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
    ModelProvider,
    T,
)
from app.llm.pricing import cost_usd

logger = logging.getLogger(__name__)

# Models that accept the server-side refusal fallback (`fallbacks: "default"`).
_FALLBACK_MODELS = frozenset(
    {
        "claude-fable-5-2",
        "claude-fable-5-1",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-sonnet-5-5",
    }
)
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_HEALTH_TTL_SECONDS = 60.0


def split_system(messages: list[ChatMessage]) -> tuple[str, list[dict[str, str]]]:
    """The provider-neutral list carries system prompts as messages; the cloud APIs take
    them as a separate field."""
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    rest = [{"role": m.role, "content": m.content} for m in messages if m.role != "system"]
    return system, rest


class AnthropicProvider(ModelProvider):
    def __init__(
        self,
        *,
        model: str,
        api_key: str | None,
        timeout_seconds: float,
        min_output_tokens: int,
        effort: str | None,
        refusal_fallback: bool,
        prices: tuple[float, float] | None,
        http_client: Any = None,  # an httpx2.Client, injectable for tests
    ) -> None:
        self.model_name = model
        self._min_output = min_output_tokens
        self._effort = effort
        self._fallback = refusal_fallback and model in _FALLBACK_MODELS
        self._prices = prices
        # api_key=None lets the SDK find credentials itself (ANTHROPIC_API_KEY in the process
        # environment, or an `ant auth login` profile).
        self._client = anthropic.Anthropic(
            api_key=api_key,
            timeout=timeout_seconds,
            max_retries=2,
            http_client=http_client,
        )
        self._health: tuple[float, LLMHealth] | None = None

    # ---------- public API ----------

    def chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float | None = None,  # noqa: ARG002 - not accepted by current Claude models
        max_tokens: int | None = None,
    ) -> ChatResult:
        response, ms = self._call("create", messages, max_tokens=max_tokens)
        return self._to_result(response, ms)

    def structured(
        self,
        messages: list[ChatMessage],
        schema: type[T],
        *,
        max_tokens: int | None = None,
    ) -> tuple[T, ChatResult]:
        response, ms = self._call("parse", messages, max_tokens=max_tokens, output_format=schema)
        result = self._to_result(response, ms)
        parsed = getattr(response, "parsed_output", None)
        if not isinstance(parsed, schema):
            raise LLMResponseError("Model output did not match the required schema")
        return parsed, result

    def health(self) -> LLMHealth:
        """Looks the model up in the Models API (free, no tokens), at most once a minute."""
        now = time.monotonic()
        if self._health and now - self._health[0] < _HEALTH_TTL_SECONDS:
            return self._health[1]
        try:
            self._client.with_options(timeout=5.0, max_retries=0).models.retrieve(self.model_name)
            h = LLMHealth(True, self.model_name, model_installed=True, model_loaded=True)
        except anthropic.NotFoundError:
            h = LLMHealth(True, self.model_name, detail="unknown model")
        except anthropic.AnthropicError as exc:
            h = LLMHealth(False, self.model_name, detail=type(exc).__name__)
        self._health = (now, h)
        return h

    def close(self) -> None:
        self._client.close()

    # ---------- internals ----------

    def _call(
        self, method: str, messages: list[ChatMessage], *, max_tokens: int | None, **extra: Any
    ) -> tuple[Any, float]:
        system, rest = split_system(messages)
        params: dict[str, Any] = {
            "model": self.model_name,
            "max_tokens": max(max_tokens or 0, self._min_output),
            "messages": rest,
            **extra,
        }
        if system:
            params["system"] = system
        if self._effort:
            params["output_config"] = {"effort": self._effort}
        if self._fallback:
            params["betas"] = [_FALLBACK_BETA]
            params["fallbacks"] = "default"

        t0 = time.perf_counter()
        try:
            response = getattr(self._client.beta.messages, method)(**params)
        except anthropic.APITimeoutError as exc:  # before APIConnectionError: it subclasses it
            raise LLMTimeoutError("Model request timed out") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMUnavailableError("Model API unreachable") from exc
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
            raise LLMUnavailableError("Model API rejected the credentials") from exc
        except anthropic.NotFoundError as exc:
            raise LLMUnavailableError(f"Model '{self.model_name}' is not available") from exc
        except anthropic.RateLimitError as exc:
            raise LLMUnavailableError("Model API rate limit reached") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"Model API error (HTTP {exc.status_code})") from exc
        except ValidationError as exc:  # the SDK validates against the schema
            raise LLMResponseError("Model output did not match the required schema") from exc
        except anthropic.AnthropicError as exc:  # e.g. the SDK could not parse the output
            raise LLMResponseError("Model output could not be used") from exc
        ms = (time.perf_counter() - t0) * 1000

        if response.stop_reason == "refusal":
            category = getattr(response.stop_details, "category", None)
            logger.warning("Model declined the request (category=%s)", category)
            raise LLMResponseError("Model declined the request")
        if response.stop_reason == "max_tokens":
            raise LLMResponseError("Model output was cut off (max_tokens)")
        return response, ms

    def _to_result(self, response: Any, ms: float) -> ChatResult:
        text = "".join(b.text for b in response.content if b.type == "text").strip()
        usage = response.usage
        out_tokens = int(usage.output_tokens or 0)
        in_tokens = (
            int(usage.input_tokens or 0)
            + int(usage.cache_read_input_tokens or 0)
            + int(usage.cache_creation_input_tokens or 0)
        )
        return ChatResult(
            content=text,
            model=response.model,
            prompt_tokens=in_tokens,
            completion_tokens=out_tokens,
            total_ms=ms,
            tokens_per_second=(out_tokens / (ms / 1000)) if ms else None,
            cost_usd=cost_usd(self._prices, in_tokens, out_tokens),
            provider="anthropic",
        )
