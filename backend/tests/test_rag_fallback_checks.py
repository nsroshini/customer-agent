"""Phase 1D options of the validated model-off fallback: verdict consistency checks and the
semantic heading check. Both are off by default, which keeps the Phase 1B behaviour."""

from pathlib import Path

import pytest

from app.core.config import Settings, get_settings
from app.rag import answer as rag_answer
from app.rag import store as rag_store
from app.rag.answer import answer_question
from app.rag.ingest import ingest_file
from app.rag.lexical import LexicalIndex
from app.rag.store import KnowledgeStore, RetrievedChunk
from tests.fakes import FakeLLM, make_store

GIFT_HEADING = "FAQ > Can I use more than one gift card on an order?"
GIFT_BODY = "Yes, you can combine up to two gift cards on one order."
ACCOUNT_HEADING = "FAQ > Do I need an account to place an order?"
ACCOUNT_BODY = "Yes. You need an account to place an order and track it."
OTHER = "Returns > Window\nYou can return most items within 30 days of delivery."


def _settings(**update: object) -> Settings:
    return get_settings().model_copy(update=update)


def _chunk(heading: str, body: str, score: float = 0.9) -> RetrievedChunk:
    section = heading.split(" > ", 1)[1]
    return RetrievedChunk("1:0", 1, "FAQ", "faq.md", section, f"{heading}\n{body}", score)


INDEX = LexicalIndex.build(
    ["1:0", "2:0", "3:0"],
    [f"{GIFT_HEADING}\n{GIFT_BODY}", f"{ACCOUNT_HEADING}\n{ACCOUNT_BODY}", OTHER],
    generation=1,
)


def _ok(question: str, chunk: RetrievedChunk, s: Settings, similarity: float | None = None) -> bool:
    calls: list[str] = []

    def heading_similarity(c: RetrievedChunk) -> float:
        calls.append(c.section)
        return similarity if similarity is not None else 0.0

    return rag_answer._fallback_evidence_ok(question, chunk, INDEX, s, heading_similarity)


def test_new_options_are_off_by_default() -> None:
    s = Settings()
    assert s.rag_fallback_mode == "original"
    assert s.rag_fallback_verdict_checks is False
    assert s.rag_fallback_min_heading_similarity == 0.0


@pytest.mark.parametrize(
    ("question", "heading", "body", "consistent"),
    [
        ("Can I use two gift cards on one order?", GIFT_HEADING, GIFT_BODY, True),
        ("Can I split one payment across two gift cards?", GIFT_HEADING, GIFT_BODY, True),
        ("Can I use three gift cards on one order?", GIFT_HEADING, GIFT_BODY, False),
        ("Can I use 3 gift cards?", GIFT_HEADING, GIFT_BODY, False),
        ("Is only one gift card allowed per order?", GIFT_HEADING, GIFT_BODY, False),
        ("Do I need an account to buy something?", ACCOUNT_HEADING, ACCOUNT_BODY, True),
        ("Can I order without an account?", ACCOUNT_HEADING, ACCOUNT_BODY, False),
        ("Can't I order as a guest?", ACCOUNT_HEADING, ACCOUNT_BODY, False),
        ("Is an account never needed?", ACCOUNT_HEADING, ACCOUNT_BODY, False),
    ],
)
def test_verdict_consistency(question: str, heading: str, body: str, consistent: bool) -> None:
    assert rag_answer._verdict_consistent(question, heading, body) is consistent


def test_verdict_checks_block_a_numeric_mismatch_the_word_rule_lets_through() -> None:
    """Phase 1B quotes "Yes, ... up to two" for three gift cards: the heading shares most words."""
    question = "Can I use more than three gift cards on an order?"
    chunk = _chunk(GIFT_HEADING, GIFT_BODY)
    assert _ok(question, chunk, _settings(rag_fallback_mode="validated"))
    assert not _ok(question, chunk, _settings(rag_fallback_verdict_checks=True))


def test_verdict_checks_leave_non_verdict_passages_alone() -> None:
    chunk = RetrievedChunk("3:0", 3, "Returns", "r.md", "Window", OTHER, 0.9)
    s = _settings(rag_fallback_verdict_checks=True)
    assert _ok("Delivered 25 days ago, can I still return it?", chunk, s)


def test_semantic_heading_path_needs_similarity_and_a_word_coverage_floor() -> None:
    question = "Do I need to create an account before buying?"
    chunk = _chunk(ACCOUNT_HEADING, ACCOUNT_BODY)
    s = _settings(
        rag_fallback_verdict_checks=True,
        rag_fallback_min_heading_similarity=0.70,
        rag_fallback_semantic_heading_min_coverage=0.20,
    )
    assert not _ok(question, chunk, s.model_copy(update={"rag_fallback_min_heading_similarity": 0}))
    assert _ok(question, chunk, s, similarity=0.80)
    assert not _ok(question, chunk, s, similarity=0.65)
    floor = s.model_copy(update={"rag_fallback_semantic_heading_min_coverage": 0.99})
    assert not _ok(question, chunk, floor, similarity=0.99)


def test_similarity_never_overrides_the_verdict_checks() -> None:
    """The questions most similar to a heading include the ones whose answer is the opposite."""
    s = _settings(
        rag_fallback_verdict_checks=True,
        rag_fallback_min_heading_similarity=0.70,
        rag_fallback_semantic_heading_min_coverage=0.0,
    )
    chunk = _chunk(GIFT_HEADING, GIFT_BODY)
    for question in ("Can I use three gift cards on one order?", "Is only one gift card allowed?"):
        assert not _ok(question, chunk, s, similarity=0.99), question


def test_semantic_path_is_not_consulted_when_off_or_when_words_already_match() -> None:
    called: list[RetrievedChunk] = []

    def similarity(c: RetrievedChunk) -> float:
        called.append(c)
        return 1.0

    chunk = _chunk(GIFT_HEADING, GIFT_BODY)
    off = _settings(rag_fallback_min_heading_similarity=0.0)
    rag_answer._fallback_evidence_ok(
        "Can I swap a gift card for cash?", chunk, INDEX, off, similarity
    )
    on = _settings(rag_fallback_min_heading_similarity=0.7)
    rag_answer._fallback_evidence_ok(
        "Can I use more than one gift card on an order?", chunk, INDEX, on, similarity
    )
    assert called == []


@pytest.fixture
def faq_store(db, tmp_path: Path) -> KnowledgeStore:
    store = make_store()
    (tmp_path / "faq.md").write_text(
        "# FAQ\n\n## Do I need an account to place an order?\n" + ACCOUNT_BODY + "\n",
        encoding="utf-8",
    )
    ingest_file(db, store, tmp_path / "faq.md")
    return store


def test_embedding_failure_fails_closed(
    faq_store: KnowledgeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(text: str) -> list[float]:
        raise RuntimeError("embedder down")

    monkeypatch.setattr(faq_store, "embed_cached", broken)
    s = _settings(
        rag_min_score=0.0,
        rag_score_margin=1.0,
        rag_fallback_mode="validated",
        rag_fallback_min_cosine=0.0,
        rag_fallback_verdict_checks=True,
        rag_fallback_min_heading_similarity=0.5,
        rag_fallback_semantic_heading_min_coverage=0.0,
    )
    question = "Is it necessary to register before buying something?"
    result = answer_question(question, store=faq_store, llm=FakeLLM(down=True), settings=s)
    assert result.mode == "refused" and result.refusal_reason == "fallback_insufficient_evidence"


def test_embed_cached_reuses_and_bounds_heading_vectors(
    faq_store: KnowledgeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    real = faq_store.embed_query

    def counting(text: str) -> list[float]:
        calls.append(text)
        return real(text)

    monkeypatch.setattr(faq_store, "embed_query", counting)
    monkeypatch.setattr(rag_store, "SHORT_CACHE_MAX", 2)
    first = faq_store.embed_cached("heading one")
    assert faq_store.embed_cached("heading one") == first and calls == ["heading one"]
    faq_store.embed_cached("heading two")
    faq_store.embed_cached("heading three")  # full: the cache is emptied, then refilled
    assert len(faq_store._short_vectors) == 1
