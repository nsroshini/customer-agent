"""Deterministic test doubles for the embedder and the LLM."""

import hashlib
import math
import re
import uuid
from typing import Any

import chromadb

from app.llm import ChatMessage, ChatResult, LLMHealth, LLMUnavailableError, ModelProvider
from app.rag.store import KnowledgeStore, chroma_settings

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
