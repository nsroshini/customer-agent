"""OpenAI provider, using the official OpenAI SDK (Responses API).

Same contract as the other providers. Temperature is not sent (reasoning models reject it);
`max_output_tokens` gets the same floor as for Claude, because reasoning tokens count
against it. Structured output uses `responses.parse(text_format=...)`, which constrains the
reply to the Pydantic schema.

Privacy: this sends prompts to OpenAI. See docs/PROVIDERS.md.
"""

import time
from typing import Any

import openai
from pydantic import ValidationError

from app.llm.anthropic_provider import split_system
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

_HEALTH_TTL_SECONDS = 60.0


class OpenAIProvider(ModelProvider):
    def __init__(
        self,
        *,
        model: str,
        api_key: str | None,
        timeout_seconds: float,
        min_output_tokens: int,
        reasoning_effort: str | None,
        prices: tuple[float, float] | None,
        http_client: Any = None,  # an httpx2.Client, injectable for tests
    ) -> None:
        self.model_name = model
        self._min_output = min_output_tokens
        self._effort = reasoning_effort
        self._prices = prices
        self._client = openai.OpenAI(
            api_key=api_key, timeout=timeout_seconds, max_retries=2, http_client=http_client
        )
        self._health: tuple[float, LLMHealth] | None = None

    def chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float | None = None,  # noqa: ARG002 - see module docstring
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
        response, ms = self._call("parse", messages, max_tokens=max_tokens, text_format=schema)
        parsed = getattr(response, "output_parsed", None)
        if not isinstance(parsed, schema):
            raise LLMResponseError("Model output did not match the required schema")
        return parsed, self._to_result(response, ms)

    def health(self) -> LLMHealth:
        now = time.monotonic()
        if self._health and now - self._health[0] < _HEALTH_TTL_SECONDS:
            return self._health[1]
        try:
            self._client.with_options(timeout=5.0, max_retries=0).models.retrieve(self.model_name)
            h = LLMHealth(True, self.model_name, model_installed=True, model_loaded=True)
        except openai.NotFoundError:
            h = LLMHealth(True, self.model_name, detail="unknown model")
        except openai.OpenAIError as exc:
            h = LLMHealth(False, self.model_name, detail=type(exc).__name__)
        self._health = (now, h)
        return h

    def close(self) -> None:
        self._client.close()

    def _call(
        self, method: str, messages: list[ChatMessage], *, max_tokens: int | None, **extra: Any
    ) -> tuple[Any, float]:
        system, rest = split_system(messages)
        params: dict[str, Any] = {
            "model": self.model_name,
            "input": rest,
            "max_output_tokens": max(max_tokens or 0, self._min_output),
            "store": False,  # don't keep customer conversations on the provider side
            **extra,
        }
        if system:
            params["instructions"] = system
        if self._effort:
            params["reasoning"] = {"effort": self._effort}

        t0 = time.perf_counter()
        try:
            response = getattr(self._client.responses, method)(**params)
        except openai.APITimeoutError as exc:
            raise LLMTimeoutError("Model request timed out") from exc
        except openai.APIConnectionError as exc:
            raise LLMUnavailableError("Model API unreachable") from exc
        except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
            raise LLMUnavailableError("Model API rejected the credentials") from exc
        except openai.NotFoundError as exc:
            raise LLMUnavailableError(f"Model '{self.model_name}' is not available") from exc
        except openai.RateLimitError as exc:
            raise LLMUnavailableError("Model API rate limit reached") from exc
        except openai.APIStatusError as exc:
            raise LLMError(f"Model API error (HTTP {exc.status_code})") from exc
        except ValidationError as exc:  # the SDK validates against the schema
            raise LLMResponseError("Model output did not match the required schema") from exc
        except openai.OpenAIError as exc:  # refusals, cut-off or unparseable output
            raise LLMResponseError("Model output could not be used") from exc
        ms = (time.perf_counter() - t0) * 1000
        if getattr(response, "status", "completed") == "incomplete":
            raise LLMResponseError("Model output was cut off")
        return response, ms

    def _to_result(self, response: Any, ms: float) -> ChatResult:
        usage = response.usage
        in_tokens = int(getattr(usage, "input_tokens", 0) or 0)
        out_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        return ChatResult(
            content=(response.output_text or "").strip(),
            model=response.model,
            prompt_tokens=in_tokens,
            completion_tokens=out_tokens,
            total_ms=ms,
            tokens_per_second=(out_tokens / (ms / 1000)) if ms else None,
            cost_usd=cost_usd(self._prices, in_tokens, out_tokens),
            provider="openai",
        )
