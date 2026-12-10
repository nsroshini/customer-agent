"""Ollama provider, using Ollama's HTTP API directly (no SDK dependency).

API reference: POST /api/chat, GET /api/tags, GET /api/ps.
"""

import logging
from typing import Any

import httpx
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

logger = logging.getLogger(__name__)

_NS_PER_MS = 1_000_000


class OllamaProvider(ModelProvider):
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        timeout_seconds: float,
        num_ctx: int,
        temperature: float,
        max_tokens: int,
        keep_alive: str,
        force_cpu: bool = False,
        transport: httpx.BaseTransport | None = None,  # injectable for tests
    ) -> None:
        self.model_name = model
        self._num_ctx = num_ctx
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._keep_alive = keep_alive
        self._force_cpu = force_cpu
        self._client = httpx.Client(
            base_url=base_url,
            # Short connect timeout: a stopped runtime should fail fast, not after 90 s.
            timeout=httpx.Timeout(timeout_seconds, connect=3.0),
            transport=transport,
        )

    # ---------- public API ----------

    def chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> ChatResult:
        data = self._post_chat(messages, temperature=temperature, max_tokens=max_tokens)
        return self._to_result(data)

    def structured(
        self,
        messages: list[ChatMessage],
        schema: type[T],
        *,
        max_tokens: int | None = None,
    ) -> tuple[T, ChatResult]:
        json_schema = schema.model_json_schema()
        attempt_messages = list(messages)
        last_error: Exception | None = None

        # One retry: small models occasionally break the schema; a second sample often works.
        for _attempt in range(2):
            data = self._post_chat(
                attempt_messages, temperature=0.0, max_tokens=max_tokens, fmt=json_schema
            )
            result = self._to_result(data)
            try:
                return schema.model_validate_json(result.content), result
            except ValidationError as exc:
                last_error = exc
                logger.warning("Structured output failed validation (%s errors)", exc.error_count())
                attempt_messages = [
                    *messages,
                    ChatMessage("assistant", result.content),
                    ChatMessage("user", "That was not valid. Reply with JSON matching the schema."),
                ]
        raise LLMResponseError("Model output did not match the required schema") from last_error

    def health(self) -> LLMHealth:
        try:
            tags = self._client.get("/api/tags", timeout=3.0).json()
            running = self._client.get("/api/ps", timeout=3.0).json()
        except (httpx.HTTPError, ValueError) as exc:
            return LLMHealth(available=False, model=self.model_name, detail=type(exc).__name__)

        installed = any(m.get("name") == self.model_name for m in tags.get("models", []))
        loaded = next(
            (m for m in running.get("models", []) if m.get("name") == self.model_name), None
        )
        gpu_fraction = None
        if loaded and loaded.get("size"):
            gpu_fraction = round(loaded.get("size_vram", 0) / loaded["size"], 3)
        return LLMHealth(
            available=True,
            model=self.model_name,
            model_installed=installed,
            model_loaded=loaded is not None,
            gpu_fraction=gpu_fraction,
            detail=None if installed else "model not pulled",
        )

    def close(self) -> None:
        self._client.close()

    # ---------- internals ----------

    def _post_chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float | None,
        max_tokens: int | None,
        fmt: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        options: dict[str, Any] = {
            "num_ctx": self._num_ctx,
            "temperature": self._temperature if temperature is None else temperature,
            "num_predict": max_tokens or self._max_tokens,
        }
        if self._force_cpu:
            options["num_gpu"] = 0
        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": False,
            "think": False,  # Qwen3 "thinking" would multiply latency on this hardware
            "keep_alive": self._keep_alive,
            "options": options,
        }
        if fmt is not None:
            payload["format"] = fmt

        try:
            response = self._client.post("/api/chat", json=payload)
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError("Model request timed out") from exc
        except httpx.TransportError as exc:
            raise LLMUnavailableError("Model runtime unreachable") from exc

        if response.status_code == 404:
            raise LLMUnavailableError(f"Model '{self.model_name}' is not installed")
        if response.status_code >= 400:
            raise LLMError(f"Model runtime error (HTTP {response.status_code})")
        try:
            return response.json()
        except ValueError as exc:
            raise LLMResponseError("Model runtime returned invalid JSON") from exc

    def _to_result(self, data: dict[str, Any]) -> ChatResult:
        eval_count = int(data.get("eval_count", 0))
        eval_ns = int(data.get("eval_duration", 0))
        return ChatResult(
            content=(data.get("message") or {}).get("content", "").strip(),
            model=data.get("model", self.model_name),
            prompt_tokens=int(data.get("prompt_eval_count", 0)),
            completion_tokens=eval_count,
            total_ms=int(data.get("total_duration", 0)) / _NS_PER_MS,
            load_ms=int(data.get("load_duration", 0)) / _NS_PER_MS,
            tokens_per_second=(eval_count / (eval_ns / 1e9)) if eval_ns else None,
            cost_usd=0.0,  # local model: no API charge
            provider="ollama",
        )
