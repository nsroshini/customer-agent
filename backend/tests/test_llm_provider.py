"""OllamaProvider unit tests against a mocked HTTP transport (no Ollama needed)."""

import json

import httpx
import pytest
from pydantic import BaseModel

from app.llm import (
    ChatMessage,
    LLMError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.llm.ollama import OllamaProvider

MODEL = "qwen3:1.7b"


def chat_reply(content: str) -> dict:
    return {
        "model": MODEL,
        "message": {"role": "assistant", "content": content},
        "prompt_eval_count": 20,
        "eval_count": 50,
        "eval_duration": 2_000_000_000,  # 2 s -> 25 tok/s
        "total_duration": 2_500_000_000,
        "load_duration": 100_000_000,
    }


def make_provider(handler, *, force_cpu: bool = False) -> OllamaProvider:
    return OllamaProvider(
        base_url="http://ollama.test",
        model=MODEL,
        timeout_seconds=5,
        num_ctx=4096,
        temperature=0.2,
        max_tokens=256,
        keep_alive="5m",
        force_cpu=force_cpu,
        transport=httpx.MockTransport(handler),
    )


MSGS = [ChatMessage("user", "Hello")]


def test_chat_sends_safe_defaults_and_parses_metrics() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=chat_reply("  Hi there!  "))

    result = make_provider(handler).chat(MSGS)

    assert result.content == "Hi there!"
    assert result.completion_tokens == 50
    assert result.tokens_per_second == pytest.approx(25.0)
    assert result.total_ms == pytest.approx(2500.0)
    assert seen["think"] is False and seen["stream"] is False
    assert seen["options"] == {"num_ctx": 4096, "temperature": 0.2, "num_predict": 256}


def test_force_cpu_sets_num_gpu_zero() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=chat_reply("ok"))

    make_provider(handler, force_cpu=True).chat(MSGS)
    assert seen["options"]["num_gpu"] == 0


class Intent(BaseModel):
    intent: str
    confidence: float


def test_structured_output_validated_and_schema_sent() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=chat_reply('{"intent": "order_status", "confidence": 0.9}'))

    parsed, _ = make_provider(handler).structured(MSGS, Intent)
    assert parsed == Intent(intent="order_status", confidence=0.9)
    assert seen["format"]["properties"].keys() == {"intent", "confidence"}
    assert seen["options"]["temperature"] == 0.0


def test_structured_output_retries_once_then_succeeds() -> None:
    replies = iter(["not json", '{"intent": "refund", "confidence": 0.5}'])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_reply(next(replies)))

    parsed, _ = make_provider(handler).structured(MSGS, Intent)
    assert parsed.intent == "refund"


def test_structured_output_gives_up_after_two_bad_answers() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_reply('{"intent": 5}'))

    with pytest.raises(LLMResponseError):
        make_provider(handler).structured(MSGS, Intent)


@pytest.mark.parametrize(
    ("raised", "expected"),
    [
        (httpx.ConnectError("refused"), LLMUnavailableError),
        (httpx.ReadTimeout("slow"), LLMTimeoutError),
    ],
)
def test_transport_failures_map_to_typed_errors(raised, expected) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise raised

    with pytest.raises(expected):
        make_provider(handler).chat(MSGS)


def test_missing_model_and_server_errors() -> None:
    with pytest.raises(LLMUnavailableError):
        make_provider(lambda r: httpx.Response(404, json={"error": "not found"})).chat(MSGS)
    with pytest.raises(LLMError):
        make_provider(lambda r: httpx.Response(500, text="boom")).chat(MSGS)


def test_health_reports_gpu_fraction() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODEL}]})
        return httpx.Response(
            200, json={"models": [{"name": MODEL, "size": 2000, "size_vram": 1500}]}
        )

    h = make_provider(handler).health()
    assert h.available and h.model_installed and h.model_loaded
    assert h.gpu_fraction == 0.75


def test_health_never_raises_when_runtime_is_down() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    h = make_provider(handler).health()
    assert h.available is False and h.model_loaded is False


def test_llm_health_endpoint_is_staff_only(client, make_user, login) -> None:
    make_user("alice@example.com")
    assert client.get("/api/health/llm").status_code == 401
    assert client.get("/api/health/llm", headers=login("alice@example.com")).status_code == 403
