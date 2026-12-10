"""LLM observability with Langfuse (self-hostable, open source). Off unless configured.

What is traced, as one trace per chat turn:
- the turn itself (agent span): intent, how it was decided, risk level, tools, latency;
- each model call (generation): provider, model, tokens, cost, latency, output schema, errors;
- each tool call (tool span): tool name and outcome;
- each knowledge-base retrieval (retriever span): chunk ids and similarity scores.

Privacy: message text, prompts and model output are NOT sent unless
LANGFUSE_CAPTURE_CONTENT=true. That matches the rest of the app, which never logs or audits
chat text. Turn it on only for a Langfuse instance you control (e.g. the self-hosted one in
docker-compose), never for production data on a shared cloud project.

Tracing must never break a request: every Langfuse call is wrapped, and failures are logged
once and ignored. With tracing off, `span()` returns a no-op and the SDK isn't imported.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Iterator
from functools import lru_cache
from typing import Any

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class _NoopSpan:
    def update(self, **_kwargs: Any) -> None:
        return None


class Tracer:
    """Thin wrapper over the Langfuse client. `client` is None when tracing is off."""

    def __init__(self, client: Any = None, *, capture_content: bool = False) -> None:
        self.client = client
        self.capture_content = capture_content
        self._warned = False

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def content(self, value: Any) -> Any:
        """Use for every input/output field: returns None unless content capture is on."""
        return value if self.capture_content else None

    @contextlib.contextmanager
    def span(self, name: str, *, as_type: str = "span", **fields: Any) -> Iterator[Any]:
        if self.client is None:
            yield _NoopSpan()
            return
        try:
            cm = self.client.start_as_current_observation(name=name, as_type=as_type, **fields)
            obs = cm.__enter__()
        except Exception:
            self._warn()
            yield _NoopSpan()
            return
        safe = _SafeSpan(obs, self)
        try:
            yield safe
        except BaseException as exc:
            safe.update(level="ERROR", status_message=type(exc).__name__)
            with contextlib.suppress(Exception):
                cm.__exit__(type(exc), exc, exc.__traceback__)
            raise
        else:
            with contextlib.suppress(Exception):
                cm.__exit__(None, None, None)

    def flush(self) -> None:
        if self.client is not None:
            with contextlib.suppress(Exception):
                self.client.flush()

    def _warn(self) -> None:
        if not self._warned:
            self._warned = True
            logger.warning("Langfuse tracing failed; continuing without it", exc_info=True)


class _SafeSpan:
    def __init__(self, obs: Any, tracer: Tracer) -> None:
        self._obs, self._tracer = obs, tracer

    def update(self, **fields: Any) -> None:
        try:
            self._obs.update(**{k: v for k, v in fields.items() if v is not None})
        except Exception:
            self._tracer._warn()


def build_tracer(span_exporter: Any = None) -> Tracer:
    s = get_settings()
    if not (s.langfuse_public_key and s.langfuse_secret_key):
        return Tracer()
    try:
        from langfuse import Langfuse

        client = Langfuse(
            public_key=s.langfuse_public_key.get_secret_value(),
            secret_key=s.langfuse_secret_key.get_secret_value(),
            base_url=s.langfuse_host,
            environment=s.environment,
            sample_rate=s.langfuse_sample_rate,
            span_exporter=span_exporter,  # tests inject an in-memory exporter
        )
    except Exception:
        logger.warning("Langfuse is configured but could not start; tracing off", exc_info=True)
        return Tracer()
    logger.info(
        "Langfuse tracing on (%s, content capture %s)",
        s.langfuse_host,
        "ON" if s.langfuse_capture_content else "off",
    )
    return Tracer(client, capture_content=s.langfuse_capture_content)


@lru_cache
def get_tracer() -> Tracer:
    return build_tracer()
