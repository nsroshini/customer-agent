"""A ModelProvider wrapper that records every model call as a Langfuse generation."""

from typing import Any

from app.llm.base import ChatMessage, ChatResult, LLMHealth, ModelProvider, T
from app.observability.tracing import Tracer


def _messages(messages: list[ChatMessage]) -> list[dict[str, str]]:
    return [{"role": m.role, "content": m.content} for m in messages]


class TracedProvider(ModelProvider):
    def __init__(self, inner: ModelProvider, tracer: Tracer) -> None:
        self.inner = inner
        self.model_name = inner.model_name
        self._tracer = tracer

    def _record(self, gen: Any, result: ChatResult, output: Any) -> None:
        usage = {"input": result.prompt_tokens, "output": result.completion_tokens}
        gen.update(
            model=result.model,
            output=self._tracer.content(output),
            usage_details=usage,
            cost_details={"total": result.cost_usd} if result.cost_usd is not None else None,
            metadata={"provider": result.provider, "latency_ms": round(result.total_ms, 1)},
        )

    def chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> ChatResult:
        with self._tracer.span(
            "llm.chat",
            as_type="generation",
            model=self.model_name,
            input=self._tracer.content(_messages(messages)),
        ) as gen:
            result = self.inner.chat(messages, temperature=temperature, max_tokens=max_tokens)
            self._record(gen, result, result.content)
            return result

    def structured(
        self,
        messages: list[ChatMessage],
        schema: type[T],
        *,
        max_tokens: int | None = None,
    ) -> tuple[T, ChatResult]:
        with self._tracer.span(
            f"llm.structured.{schema.__name__}",
            as_type="generation",
            model=self.model_name,
            input=self._tracer.content(_messages(messages)),
            metadata={"schema": schema.__name__},
        ) as gen:
            parsed, result = self.inner.structured(messages, schema, max_tokens=max_tokens)
            self._record(gen, result, parsed.model_dump())
            return parsed, result

    def health(self) -> LLMHealth:
        return self.inner.health()
