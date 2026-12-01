"""Builds the configured provider. The only place that knows which provider classes exist."""

from functools import lru_cache

from app.core.config import get_settings
from app.llm.base import ModelProvider
from app.llm.ollama import OllamaProvider


@lru_cache
def get_llm() -> ModelProvider:
    s = get_settings()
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
    raise ValueError(f"Unknown LLM provider: {s.llm_provider}")
