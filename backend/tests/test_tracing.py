"""Langfuse tracing: spans are produced, content stays out by default, failures never break a
request. Spans go to an in-memory OpenTelemetry exporter; nothing is sent anywhere."""

import json

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import BaseModel

from app.agent.graph import SupportAgent
from app.agent.intents import IntentClassifier
from app.api.chat import get_agent
from app.llm import ChatMessage
from app.llm.traced import TracedProvider
from app.main import app
from app.observability.tracing import Tracer
from tests.fakes import FakeLLM

SECRET_TEXT = "my-private-message-4242"


# Langfuse keeps one client per public key, so the tests share one client and one exporter.
_EXPORTER = InMemorySpanExporter()
_CLIENT = None


def langfuse_tracer(_exporter: InMemorySpanExporter, *, capture: bool) -> Tracer:
    global _CLIENT
    if _CLIENT is None:
        from langfuse import Langfuse

        _CLIENT = Langfuse(
            public_key="pk-lf-test",
            secret_key="sk-lf-test",
            base_url="http://langfuse.invalid",
            span_exporter=_EXPORTER,
        )
    _EXPORTER.clear()
    return Tracer(_CLIENT, capture_content=capture)


def finished(tracer: Tracer, exporter: InMemorySpanExporter) -> list:
    tracer.flush()
    return list(exporter.get_finished_spans())


def all_attributes(spans: list) -> str:
    return json.dumps([dict(s.attributes or {}) for s in spans], default=str)


@pytest.fixture
def traced(monkeypatch):
    """Route the app's tracer to an in-memory exporter. Returns (tracer, exporter, set_capture)."""
    exporter = _EXPORTER
    tracer = langfuse_tracer(exporter, capture=False)
    for module in ("app.services.chat", "app.tools.registry", "app.rag.answer"):
        monkeypatch.setattr(f"{module}.get_tracer", lambda: tracer)
    yield tracer, exporter
    exporter.clear()


@pytest.fixture
def fake_agent():
    llm = FakeLLM({"intent": "unclear"})
    app.dependency_overrides[get_agent] = lambda: SupportAgent(
        llm=llm, store=None, classifier=IntentClassifier(None, llm)
    )
    yield
    app.dependency_overrides.clear()


def test_disabled_tracer_is_a_noop() -> None:
    tracer = Tracer()
    assert not tracer.enabled
    with tracer.span("x") as span:
        span.update(metadata={"a": 1})
    assert tracer.content("text") is None


def test_chat_turn_and_tool_spans_without_content(
    traced, fake_agent, client, make_user, make_order, login
) -> None:
    tracer, exporter = traced
    alice = make_user("alice@example.com")
    make_order(alice, "ORD-10001")
    h = login("alice@example.com")
    r = client.post(
        "/api/chat", json={"message": f"where is order ORD-10001 {SECRET_TEXT}"}, headers=h
    )
    assert r.status_code == 200

    spans = finished(tracer, exporter)
    names = [s.name for s in spans]
    assert "chat.turn" in names
    assert any(n.startswith("tool.") for n in names)
    attrs = all_attributes(spans)
    assert "metadata.intent" in attrs  # metadata is there
    assert SECRET_TEXT not in attrs  # message text is not


def test_content_capture_is_opt_in(traced, fake_agent, client, make_user, login) -> None:
    tracer, exporter = traced
    tracer.capture_content = True
    make_user("alice@example.com")
    client.post(
        "/api/chat", json={"message": f"hello {SECRET_TEXT}"}, headers=login("alice@example.com")
    )
    assert SECRET_TEXT in all_attributes(finished(tracer, exporter))


class Answer(BaseModel):
    value: str


def test_model_calls_become_generations_with_usage() -> None:
    exporter = _EXPORTER
    tracer = langfuse_tracer(exporter, capture=False)
    provider = TracedProvider(FakeLLM({"value": "ok"}), tracer)

    parsed, _ = provider.structured([ChatMessage("user", SECRET_TEXT)], Answer)
    assert parsed.value == "ok"

    spans = finished(tracer, exporter)
    gen = next(s for s in spans if s.name == "llm.structured.Answer")
    attrs = json.dumps(dict(gen.attributes), default=str)
    assert "generation" in attrs
    assert "usage" in attrs
    assert SECRET_TEXT not in attrs


def test_tracing_failure_never_breaks_the_request(
    fake_agent, client, make_user, login, monkeypatch
):
    class Broken:
        def start_as_current_observation(self, **_kw: object) -> None:
            raise RuntimeError("langfuse down")

        def flush(self) -> None:
            raise RuntimeError("langfuse down")

    tracer = Tracer(Broken())
    for module in ("app.services.chat", "app.tools.registry", "app.rag.answer"):
        monkeypatch.setattr(f"{module}.get_tracer", lambda: tracer)
    make_user("alice@example.com")
    r = client.post("/api/chat", json={"message": "hello"}, headers=login("alice@example.com"))
    assert r.status_code == 200
    tracer.flush()


def test_errors_are_marked_and_reraised() -> None:
    exporter = _EXPORTER
    tracer = langfuse_tracer(exporter, capture=False)
    with pytest.raises(ValueError), tracer.span("boom"):
        raise ValueError("x")
    span = next(s for s in finished(tracer, exporter) if s.name == "boom")
    assert "ERROR" in json.dumps(dict(span.attributes), default=str)
