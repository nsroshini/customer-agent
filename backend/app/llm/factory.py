"""Builds the configured provider. The only place that knows which provider classes exist."""

import logging
from functools import lru_cache

from app.core.config import ConfigError, Settings, get_settings
from app.llm.base import ModelProvider
from app.llm.ollama import OllamaProvider
from app.llm.pricing import price_for

logger = logging.getLogger(__name__)


def build_provider(s: Settings) -> ModelProvider:
    def prices(model: str) -> tuple[float, float] | None:
        return price_for(
            model,
            input_override=s.llm_price_input_per_mtok,
            output_override=s.llm_price_output_per_mtok,
        )

    def secret(value: object) -> str | None:
        return value.get_secret_value() if value is not None else None  # type: ignore[attr-defined]

    if s.llm_provider == "ollama":
        return OllamaProvider(
            base_url=s.ollama_base_url,
            model=s.llm_model,
            timeout_seconds=s.llm_timeout_seconds,
            num_ctx=s.llm_num_ctx,
            temperature=s.llm_temperature,
            max_tokens=s.llm_max_tokens,
            keep_alive=s.llm_keep_alive,
            force_cpu=s.llm_force_cpu,
        )
    if s.llm_provider == "anthropic":
        # Imported here so the local-only setup never loads the cloud SDKs.
        from app.llm.anthropic_provider import AnthropicProvider

        return AnthropicProvider(
            model=s.anthropic_model,
            api_key=secret(s.anthropic_api_key),
            timeout_seconds=s.llm_timeout_seconds,
            min_output_tokens=s.llm_cloud_min_output_tokens,
            effort=s.anthropic_effort,
            refusal_fallback=s.anthropic_refusal_fallback,
            prices=prices(s.anthropic_model),
        )
    if s.llm_provider == "openai":
        from app.llm.openai_provider import OpenAIProvider

        if not s.openai_model:
            raise ConfigError("OPENAI_MODEL is required when LLM_PROVIDER=openai.")
        return OpenAIProvider(
            model=s.openai_model,
            api_key=secret(s.openai_api_key),
            timeout_seconds=s.llm_timeout_seconds,
            min_output_tokens=s.llm_cloud_min_output_tokens,
            reasoning_effort=s.openai_reasoning_effort,
            prices=prices(s.openai_model),
            base_url=s.openai_base_url,
        )
    raise ValueError(f"Unknown LLM provider: {s.llm_provider}")


@lru_cache
def get_llm() -> ModelProvider:
    s = get_settings()
    provider = build_provider(s)
    from app.observability import get_tracer

    tracer = get_tracer()
    if tracer.enabled:
        from app.llm.traced import TracedProvider

        provider = TracedProvider(provider, tracer)
    if s.llm_provider != "ollama":
        logger.warning(
            "LLM_PROVIDER=%s: messages that reach the model are sent to a cloud API "
            "(see docs/PROVIDERS.md). Use LLM_PROVIDER=ollama to keep everything local.",
            s.llm_provider,
        )
    return provider
