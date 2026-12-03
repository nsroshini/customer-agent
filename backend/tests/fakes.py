"""Deterministic test doubles for the embedder and the LLM."""

import hashlib
import math
import re
import uuid
from pathlib import Path
from typing import Any

import chromadb
import httpx
from fastapi.testclient import TestClient

from app.integrations.remote import ConnectivityMonitor, RemoteServices
from app.llm import ChatMessage, ChatResult, LLMHealth, LLMUnavailableError, ModelProvider
from app.rag.store import KnowledgeStore, chroma_settings
from mock_remote.app import create_app as create_mock_app

_WORD = re.compile(r"[a-z0-9]+")


class FakeEmbedder:
    """Bag-of-words hashing embedder: texts sharing words get similar vectors."""

    name = "fake-hash-256"
    dim = 256

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            v = [0.0] * self.dim
            for word in _WORD.findall(text.lower()):
                if len(word) < 3:
                    continue
                h = int(hashlib.md5(word.encode(), usedforsecurity=False).hexdigest(), 16)
                v[h % self.dim] += 1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            vectors.append([x / norm for x in v])
        return vectors


def make_store() -> KnowledgeStore:
    client = chromadb.EphemeralClient(settings=chroma_settings())
    return KnowledgeStore(client, FakeEmbedder(), f"test_{uuid.uuid4().hex[:8]}")


class FakeLLM(ModelProvider):
    """Returns a scripted structured answer and records every prompt it received."""

    model_name = "fake-llm"

    def __init__(
        self, structured_reply: dict[str, Any] | None = None, *, down: bool = False
    ) -> None:
        # Tests state only the fields they care about; the rest default to a "not found" reply.
        defaults = {"found": False, "yes_no": "n/a", "answer": "", "citations": []}
        self.structured_reply = {**defaults, **(structured_reply or {})}
        self.down = down
        self.calls: list[list[ChatMessage]] = []

    def chat(self, messages, *, temperature=None, max_tokens=None) -> ChatResult:  # noqa: ANN001
        self.calls.append(messages)
        if self.down:
            raise LLMUnavailableError("down")
        return ChatResult(content="ok", model=self.model_name)

    def structured(self, messages, schema, *, max_tokens=None):  # noqa: ANN001, ANN201
        self.calls.append(messages)
        if self.down:
            raise LLMUnavailableError("down")
        return schema.model_validate(self.structured_reply), ChatResult("{}", self.model_name)

    def health(self) -> LLMHealth:
        return LLMHealth(available=not self.down, model=self.model_name)


# --- Remote services (Phase 8) -------------------------------------------------------------


def _refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


def offline_remote() -> RemoteServices:
    """A remote whose network is down: every request fails instantly with ConnectError."""
    http = httpx.Client(base_url="http://remote.invalid", transport=httpx.MockTransport(_refuse))
    return RemoteServices(http, ConnectivityMonitor(http, ttl_seconds=60))


class MockRemote:
    """The mock shipping/helpdesk app, served in-process (no sockets) through TestClient,
    which is an httpx.Client. `fail_next(n, exc)` makes the next n requests raise, e.g. a
    timeout; `mode(...)` drives the mock's own fault switch (ok/down/error)."""

    def __init__(self, data_dir: Path) -> None:
        self.clock = 0.0  # monitor clock in seconds; advance it to expire the cached state
        self.app = create_mock_app(data_dir=data_dir)
        self.http = TestClient(self.app, base_url="http://mock-remote")
        self._failures: list[type[httpx.HTTPError]] = []
        original = self.http.request

        def request(method: str, url: Any, **kwargs: Any) -> httpx.Response:
            if self._failures:
                exc = self._failures.pop(0)
                raise exc("injected", request=httpx.Request(method, f"http://mock-remote{url}"))
            kwargs.pop("timeout", None)  # TestClient has no timeouts (and warns about them)
            return original(method, url, **kwargs)

        self.http.request = request  # type: ignore[method-assign]
        self.monitor = ConnectivityMonitor(self.http, ttl_seconds=60, clock=lambda: self.clock)
        self.remote = RemoteServices(self.http, self.monitor)

    def tick(self, seconds: float = 61) -> None:
        self.clock += seconds

    def mode(self, value: str) -> None:
        assert self.http.post("/_control", json={"mode": value}).status_code == 200

    def fail_next(self, n: int, exc: type[httpx.HTTPError] = httpx.ReadTimeout) -> None:
        self._failures.extend([exc] * n)

    def helpdesk_tickets(self) -> list[dict[str, Any]]:
        return self.http.get("/helpdesk/tickets").json()
