"""Shared synthetic passages and helpers for the Phase 1E answer-experiment tests.

The passages are synthetic policy text in the shape of the sample documents, not benchmark
questions or answers."""

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

from app.core.config import Settings, get_settings
from app.rag import answer as rag_answer
from app.rag.answer import RagAnswer, answer_question
from app.rag.lexical import LexicalIndex
from app.rag.store import RetrievedChunk
from tests.fakes import FakeLLM

REPO = Path(__file__).resolve().parents[2]

SHIPPING = (
    "Returns > Return shipping costs\nReturn shipping is free if the item arrived damaged, "
    "defective, or was the wrong item. For all other returns a flat return shipping fee of "
    "150 INR is deducted from the refund."
)
FINAL_SALE = (
    "Returns > Items that cannot be returned\nFinal-sale items, including anything sold as "
    "clearance, cannot be returned or refunded."
)
NOT_COVERED = (
    "Warranty > What the warranty does not cover\nThe warranty does not cover accidental "
    "damage, normal wear and tear, or loss and theft."
)
AFTER_WINDOW = (
    "Warranty > Warranty after a return window\nThe warranty continues after the 30-day return "
    "window ends. You can still make a warranty claim for a manufacturing defect."
)
GIFT = (
    "FAQ > Can I use more than one gift card on an order?\nYes, you can combine up to two gift "
    "cards on one order."
)
WINDOW = (
    "Returns > Return window\nYou can return most items within 30 days of the delivery date. "
    "Express delivery takes 1 to 2 business days and costs 199 INR."
)
MISUSE = (
    "Returns > Misuse\nItems damaged through misuse are not eligible for a return, but may be "
    "covered by the warranty if the fault is a manufacturing defect."
)
ALL = [SHIPPING, FINAL_SALE, NOT_COVERED, AFTER_WINDOW, GIFT, WINDOW, MISUSE]
INDEX = LexicalIndex.build([f"{i}:0" for i in range(len(ALL))], ALL, generation=1)


def settings(experiments: str = "", **update: object) -> Settings:
    return get_settings().model_copy(update={"rag_experiments": experiments, **update})


class Store:
    """Just enough of KnowledgeStore for answer_question with retrieval patched out."""

    def __init__(self, texts: list[str]) -> None:
        self.index = LexicalIndex.build([f"{i}:0" for i in range(len(texts))], texts, generation=1)

    def lexical_index(self) -> LexicalIndex:
        return self.index

    def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.0]

    def embed_cached(self, text: str) -> list[float]:
        return [1.0, 0.0]


def chunks(*texts: str, score: float = 0.8) -> list[RetrievedChunk]:
    out = []
    for i, t in enumerate(texts):
        title, _, rest = t.partition(" > ")
        section = rest.split("\n", 1)[0]
        out.append(RetrievedChunk(f"{i}:0", i, title, f"{title.lower()}.md", section, t, score))
    return out


def ask(
    monkeypatch: pytest.MonkeyPatch,
    question: str,
    reply: dict | None,
    texts: list[str],
    experiments: str = "",
    *,
    answer_fn: Callable[..., RagAnswer] = answer_question,
    **update: object,
) -> tuple[RagAnswer, FakeLLM]:
    """Run the answer pipeline on fixed passages with a scripted model reply (None: model down)."""
    found = chunks(*texts)
    monkeypatch.setattr(rag_answer, "retrieve", lambda *a, **k: found)
    llm = FakeLLM(reply, down=reply is None)
    s = settings(experiments, **update)
    return answer_fn(question, store=Store(texts), llm=llm, settings=s), llm


def load_evaluation_module(name: str) -> ModuleType:
    """Import a module from evaluation/ (they are scripts, not a package)."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, REPO / "evaluation" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
