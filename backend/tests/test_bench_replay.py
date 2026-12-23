"""The retrieval benchmark's record/replay of model outputs (Phase 1E). Replay must reproduce a
recorded run exactly and must never fall through to a live model call."""

import importlib.util
import sys
from pathlib import Path

import pytest

from app.llm import ChatMessage, LLMTimeoutError
from app.rag.answer import GroundedAnswer
from tests.fakes import FakeLLM

REPO = Path(__file__).resolve().parents[2]


def _load_bench():  # noqa: ANN202
    if "retrieval_bench" in sys.modules:
        return sys.modules["retrieval_bench"]
    spec = importlib.util.spec_from_file_location(
        "retrieval_bench", REPO / "evaluation" / "retrieval_bench.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["retrieval_bench"] = module
    spec.loader.exec_module(module)
    return module


bench = _load_bench()
MESSAGES = [
    ChatMessage(role="system", content="rules"),
    ChatMessage(role="user", content="<sources>...</sources>\n<question>Can I?</question>"),
]
REPLY = {"found": True, "yes_no": "yes", "answer": "Yes, you can.", "citations": [1]}


def test_replay_returns_the_recorded_output() -> None:
    recorder = bench.RecordingLLM(FakeLLM(REPLY))
    parsed, _ = recorder.structured(MESSAGES, GroundedAnswer)
    (record,) = recorder.calls.values()
    assert record == {"q": "Can I?", "parsed": parsed.model_dump()}
    replayed, _ = bench.ReplayLLM(recorder.calls, "test").structured(MESSAGES, GroundedAnswer)
    assert replayed == parsed


def test_replay_reraises_a_recorded_error() -> None:
    class Slow(FakeLLM):
        def structured(self, messages, schema, *, max_tokens=None):  # noqa: ANN001, ANN202
            raise LLMTimeoutError("slow")

    recorder = bench.RecordingLLM(Slow())
    with pytest.raises(LLMTimeoutError):
        recorder.structured(MESSAGES, GroundedAnswer)
    with pytest.raises(LLMTimeoutError):
        bench.ReplayLLM(recorder.calls, "test").structured(MESSAGES, GroundedAnswer)


def test_replay_never_answers_an_unrecorded_prompt() -> None:
    other = [MESSAGES[0], ChatMessage(role="user", content="<question>Other?</question>")]
    replay = bench.ReplayLLM({}, "test")
    with pytest.raises(RuntimeError, match="no recorded output"):
        replay.structured(other, GroundedAnswer)
    with pytest.raises(RuntimeError):
        replay.chat(other)


def test_experiment_profiles_combine_and_reject_unknown_names() -> None:
    assert bench.experiment_set("e0") == ""
    assert bench.experiment_set("e1+e2c") == "citation_check,prompt_v2"
    assert bench.experiment_set("e1+e1") == "prompt_v2"
    with pytest.raises(SystemExit):
        bench.experiment_set("e1+nope")


# ---------- index preflight and invalid runs (evaluation/preflight.py) ----------

preflight = sys.modules["preflight"]  # imported by retrieval_bench


def _indexed_store():  # noqa: ANN202
    from app.rag.chunking import Chunk
    from tests.fakes import make_store

    store = make_store()
    texts = [
        "Returns > Window\nYou can return most items within 30 days of delivery.",
        "Shipping > Fees\nStandard shipping costs 79 INR below 999 INR.",
        "Warranty > Cover\nThe warranty covers manufacturing defects for 12 months.",
    ]
    store.add_document_chunks(
        doc_id=1,
        source="policy.md",
        title="Policy",
        category="policy",
        chunks=[Chunk(i, t.split("\n")[0], t) for i, t in enumerate(texts)],
    )
    return store


def test_preflight_passes_on_a_working_index() -> None:
    report = preflight.index_preflight(_indexed_store(), expected_chunks=3)
    assert report["ok"] and report["self_retrieval"] == "3/3" and report["problems"] == []


def test_preflight_fails_on_an_empty_or_incomplete_index() -> None:
    from tests.fakes import make_store

    assert preflight.index_preflight(make_store())["problems"] == ["the index is empty"]
    short = preflight.index_preflight(_indexed_store(), expected_chunks=54)
    assert not short["ok"] and "expected 54" in short["problems"][0]


def test_preflight_fails_when_retrieval_does_not_find_known_text(monkeypatch) -> None:  # noqa: ANN001
    store = _indexed_store()
    monkeypatch.setattr(store, "query", lambda text, k, embedding=None: [])
    report = preflight.index_preflight(store)
    assert not report["ok"] and report["self_retrieval"] == "0/3"


def test_query_watch_flags_empty_results_from_a_non_empty_index(monkeypatch) -> None:  # noqa: ANN001
    store = _indexed_store()
    watch = preflight.QueryWatch(store)
    start = watch.snapshot()
    assert store.query("return window", 2)  # a working query
    assert watch.since(start) == {
        "valid": True,
        "vector_queries": 1,
        "empty_from_non_empty_index": 0,
    }
    real = store._collection

    class Broken:  # the observed failure: a non-empty collection answers with no ids
        def count(self) -> int:
            return real.count()

        def query(self, **kwargs):  # noqa: ANN003, ANN202
            return {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}

    monkeypatch.setattr(store, "_handle", Broken())
    assert store.query("return window", 2) == []
    assert watch.since(start)["valid"] is False
    assert watch.since(start)["empty_from_non_empty_index"] == 1
