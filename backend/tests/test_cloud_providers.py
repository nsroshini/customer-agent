"""Anthropic and OpenAI providers against mocked HTTP transports (no keys, no network)."""

import json
from typing import Literal

import httpx2
import pytest
from pydantic import BaseModel

from app.core.config import ConfigError, load_settings
from app.llm import ChatMessage, LLMResponseError, LLMTimeoutError, LLMUnavailableError
from app.llm.anthropic_provider import AnthropicProvider
from app.llm.factory import build_provider
from app.llm.openai_provider import OpenAIProvider
from app.llm.pricing import cost_usd, price_for

MSGS = [ChatMessage("system", "Be brief."), ChatMessage("user", "Hello")]


class Guess(BaseModel):
    intent: Literal["order_status", "refund_request"]


# ---------------------------------------------------------------- Anthropic


def claude_reply(text: str, *, stop: str = "end_turn", model: str = "claude-opus-5-5") -> dict:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": text}],
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": 1000, "output_tokens": 200},
    }


def make_claude(handler, *, model: str = "claude-opus-5-5", **kw) -> AnthropicProvider:
    defaults = {
        "api_key": "test-key",
        "timeout_seconds": 5,
        "min_output_tokens": 2048,
        "effort": "low",
        "refusal_fallback": True,
        "prices": price_for(model),
    }
    return AnthropicProvider(
        model=model,
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
        **(defaults | kw),
    )


def test_claude_chat_request_shape_and_cost() -> None:
    seen: dict = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(request.content)
        seen["beta"] = request.headers.get("anthropic-beta", "")
        return httpx2.Response(200, json=claude_reply("  Hi!  "))

    result = make_claude(handler).chat(MSGS, temperature=0.7, max_tokens=30)

    body = seen["body"]
    assert result.content == "Hi!"
    assert body["system"] == "Be brief."
    assert body["messages"] == [{"role": "user", "content": "Hello"}]
    assert body["max_tokens"] == 2048  # floor for a thinking model, not the 30 asked for
    assert "temperature" not in body  # rejected by current Claude models
    assert body["output_config"] == {"effort": "low"}
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in seen["beta"]
    # Opus 5.5: $4 in / $20 out per MTok -> 1000 * 4e-6 + 200 * 20e-6
    assert result.cost_usd == pytest.approx(0.008)
    assert result.provider == "anthropic"


def test_claude_no_fallback_on_unsupported_model() -> None:
    seen: dict = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(request.content)
        return httpx2.Response(200, json=claude_reply("ok", model="claude-haiku-5-5"))

    make_claude(handler, model="claude-haiku-5-5", effort=None).chat(MSGS)
    assert "fallbacks" not in seen["body"]
    assert "output_config" not in seen["body"]


def test_claude_structured_output() -> None:
    seen: dict = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(request.content)
        return httpx2.Response(200, json=claude_reply('{"intent": "refund_request"}'))

    guess, result = make_claude(handler).structured(MSGS, Guess, max_tokens=30)
    assert guess.intent == "refund_request"
    assert seen["body"]["output_config"]["format"]["type"] == "json_schema"
    assert seen["body"]["output_config"]["effort"] == "low"
    assert result.completion_tokens == 200


def test_claude_refusal_and_truncation_become_response_errors() -> None:
    for stop in ("refusal", "max_tokens"):
        provider = make_claude(
            lambda _r, s=stop: httpx2.Response(200, json=claude_reply("", stop=s))
        )
        with pytest.raises(LLMResponseError):
            provider.chat(MSGS)


def test_claude_schema_violation_is_a_response_error() -> None:
    provider = make_claude(lambda _r: httpx2.Response(200, json=claude_reply('{"intent": "x"}')))
    with pytest.raises(LLMResponseError):
        provider.structured(MSGS, Guess)


def test_claude_errors_map_to_app_errors() -> None:
    def auth_fail(_r: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            401, json={"type": "error", "error": {"type": "authentication_error"}}
        )

    with pytest.raises(LLMUnavailableError):
        make_claude(auth_fail).chat(MSGS)

    def timeout(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    with pytest.raises(LLMTimeoutError):
        make_claude(timeout).chat(MSGS)


def test_claude_health_is_cached() -> None:
    calls = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url.path)
        return httpx2.Response(
            200,
            json={
                "id": "claude-opus-5-5",
                "type": "model",
                "display_name": "Claude Opus 5.5",
                "created_at": "2026-01-01T00:00:00Z",
            },
        )

    provider = make_claude(handler)
    assert provider.health().model_installed
    provider.health()
    assert len(calls) == 1


# ---------------------------------------------------------------- OpenAI


def openai_reply(text: str, *, status: str = "completed") -> dict:
    return {
        "id": "resp_test",
        "object": "response",
        "created_at": 0,
        "model": "test-model",
        "status": status,
        "output": [
            {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ],
        "parallel_tool_calls": False,
        "tool_choice": "auto",
        "tools": [],
        "usage": {
            "input_tokens": 500,
            "output_tokens": 100,
            "total_tokens": 600,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 0},
        },
    }


def make_openai(handler, **kw) -> OpenAIProvider:
    defaults = {
        "api_key": "test-key",
        "timeout_seconds": 5,
        "min_output_tokens": 1024,
        "reasoning_effort": None,
        "prices": (1.0, 2.0),
    }
    return OpenAIProvider(
        model="test-model",
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
        **(defaults | kw),
    )


def test_openai_structured_request_shape_and_cost() -> None:
    seen: dict = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(request.content)
        return httpx2.Response(200, json=openai_reply('{"intent": "order_status"}'))

    guess, result = make_openai(handler, reasoning_effort="low").structured(MSGS, Guess)
    body = seen["body"]
    assert guess.intent == "order_status"
    assert body["instructions"] == "Be brief."
    assert body["store"] is False
    assert body["max_output_tokens"] == 1024
    assert body["reasoning"] == {"effort": "low"}
    assert "temperature" not in body
    assert result.cost_usd == pytest.approx(0.0007)  # 500 * 1e-6 + 100 * 2e-6


def test_openai_incomplete_is_a_response_error() -> None:
    provider = make_openai(
        lambda _r: httpx2.Response(200, json=openai_reply("x", status="incomplete"))
    )
    with pytest.raises(LLMResponseError):
        provider.chat(MSGS)


# ---------------------------------------------------------------- config and pricing


def test_factory_builds_each_provider() -> None:
    base = {"jwt_secret_key": "k" * 40}
    assert type(build_provider(load_settings(**base))).__name__ == "OllamaProvider"
    claude = build_provider(load_settings(**base, llm_provider="anthropic", anthropic_api_key="x"))
    assert claude.model_name == "claude-opus-5-5"
    with pytest.raises(ConfigError):
        build_provider(load_settings(**base, llm_provider="openai", openai_api_key="x"))
    gpt = build_provider(
        load_settings(**base, llm_provider="openai", openai_api_key="x", openai_model="m1")
    )
    assert gpt.model_name == "m1"


def test_unknown_provider_is_rejected() -> None:
    with pytest.raises(ConfigError):
        load_settings(jwt_secret_key="k" * 40, llm_provider="gemini")


def test_price_overrides_and_unknown_models() -> None:
    assert price_for("unknown-model") is None
    assert cost_usd(None, 10, 10) is None
    assert price_for("unknown", input_override=1.0, output_override=3.0) == (1.0, 3.0)


# ---------------------------------------------------------------- OpenAI-compatible (free servers)


def chat_completion_reply(text: str, *, finish: str = "stop") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": "qwen3:4b",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": finish,
            }
        ],
        "usage": {"prompt_tokens": 300, "completion_tokens": 40, "total_tokens": 340},
    }


def make_compatible(handler) -> OpenAIProvider:
    return OpenAIProvider(
        model="qwen3:4b",
        api_key=None,
        timeout_seconds=5,
        min_output_tokens=1024,
        reasoning_effort=None,
        prices=(0.0, 0.0),
        base_url="http://127.0.0.1:11434/v1",
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
    )


def test_compatible_server_uses_chat_completions() -> None:
    seen: dict = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return httpx2.Response(200, json=chat_completion_reply('{"intent": "order_status"}'))

    guess, result = make_compatible(handler).structured(MSGS, Guess, max_tokens=30)
    body = seen["body"]
    assert seen["path"] == "/v1/chat/completions"
    assert seen["auth"] == "Bearer not-needed"  # keyless local server
    assert body["messages"][0] == {"role": "system", "content": "Be brief."}
    assert body["response_format"]["type"] == "json_schema"
    assert body["max_tokens"] == 1024
    assert guess.intent == "order_status"
    assert result.cost_usd == 0.0
    assert result.provider == "openai-compatible"


def test_compatible_server_truncation_is_an_error() -> None:
    provider = make_compatible(
        lambda _r: httpx2.Response(200, json=chat_completion_reply("partial", finish="length"))
    )
    with pytest.raises(LLMResponseError):
        provider.chat(MSGS)
