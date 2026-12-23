"""Evaluation-only tests for the Phase 1E experiments that were rejected or superseded (prompt_v2,
prompt_v2_draft, numeric_facts, unit_numbers, claim_checks, conflict_quote) and for digit_check,
the numeric check that was the default until the final release. They are not in the application
any more; evaluation/phase1e_rejected.py keeps them so that the reported results can be
reproduced. These tests pin that behaviour, and pin that the application refuses the names.
As in retrieval_bench.py, a run without numeric_validation uses digit_check: "plain" below is the
pipeline as it was before the final release. Passages are synthetic policy text."""

import pytest

from app.core.config import Settings
from app.rag.answer import NOT_FOUND_MESSAGE, SYSTEM_PROMPT, answer_question
from tests.rag_experiment_helpers import (
    AFTER_WINDOW,
    FINAL_SALE,
    GIFT,
    INDEX,
    MISUSE,
    NOT_COVERED,
    SHIPPING,
    WINDOW,
    ask,
    chunks,
    load_evaluation_module,
)

rejected = load_evaluation_module("phase1e_rejected")
APP_NAMES = {"citation_check", "multi_passage", "numeric_validation"}


def run(monkeypatch, question, reply, texts, experiments="", **update):  # noqa: ANN001, ANN201
    """The pipeline with application experiments as settings and rejected ones via the module
    (with digit_check unless numeric_validation is named, as in retrieval_bench.py)."""
    names = set(filter(None, experiments.split(",")))
    if "numeric_validation" not in names:
        names.add("digit_check")
    app = ",".join(sorted(names & APP_NAMES))
    old = frozenset(names - APP_NAMES)

    def answer(q, **kw):  # noqa: ANN001, ANN003, ANN202
        if old:
            return rejected.answer_question(q, names=old, **kw)
        return answer_question(q, **kw)

    return ask(monkeypatch, question, reply, texts, app, answer_fn=answer, **update)


def checker(*passages: str):  # noqa: ANN201
    return rejected.RejectedClaimChecker(list(passages), INDEX.idf)


def test_the_application_no_longer_accepts_the_names() -> None:
    for name in rejected.NAMES - {"prompt_v2_draft"}:
        with pytest.raises(ValueError):
            Settings(rag_experiments=name)


def test_unknown_names_are_refused_by_the_module() -> None:
    with pytest.raises(ValueError):
        rejected.answer_question("Q?", store=None, llm=None, settings=None, names={"bogus"})


# ---------- claim checks ----------


@pytest.mark.parametrize(
    ("answer", "conflict"),
    [
        ("Yes, you can return a clearance item.", True),
        ("Clearance items can be refunded.", True),
        ("No, clearance items cannot be returned.", False),
        ("Final-sale items, including clearance, cannot be returned or refunded.", False),
    ],
)
def test_polarity_conflict_with_the_matching_passage_sentence(answer: str, conflict: bool) -> None:
    assert bool(checker(FINAL_SALE, WINDOW).conflicts(answer)) is conflict


def test_known_limit_a_claim_mixing_two_rules_matches_the_general_one() -> None:
    """The check compares a claim with its closest passage sentence only. "...a clearance item
    within 30 days" is closer to the return-window sentence, so it is not flagged."""
    answer = "Yes, you can return a clearance item within 30 days."
    assert checker(FINAL_SALE, WINDOW).conflicts(answer) == []


def test_no_conflict_when_the_numbers_differ() -> None:
    """'cannot use three' and 'can combine up to two' are consistent."""
    c = checker(GIFT)
    assert c.conflicts("No, you cannot use three gift cards on one order.") == []
    assert c.conflicts("No, you cannot use 3 gift cards on one order.") == []


@pytest.mark.parametrize(
    ("question", "conflict"),
    [
        ("If you send me the wrong item, do I pay for return shipping?", True),
        ("The item arrived damaged. Is a return shipping fee deducted?", True),
        ("Who pays return shipping if I changed my mind?", False),
        ("How much is deducted when I return an item?", False),
    ],
)
def test_rule_for_all_other_cases_applied_to_the_excepted_case(
    question: str, conflict: bool
) -> None:
    answer = "A return shipping fee of 150 INR is deducted from your refund."
    assert bool(checker(SHIPPING).other_case_conflicts(answer, question)) is conflict


def test_the_excepted_rule_itself_is_never_a_conflict() -> None:
    answer = "Return shipping is free because the item was the wrong item."
    question = "If you send me the wrong item, do I pay for return shipping?"
    assert checker(SHIPPING).other_case_conflicts(answer, question) == []


def test_claim_that_no_passage_supports() -> None:
    assert checker(AFTER_WINDOW).unsupported("The warranty covers accidental damage.")
    assert not checker(NOT_COVERED).unsupported("Theft is not covered by the warranty.")


def test_speculation_only_when_no_passage_hedges_the_same_way() -> None:
    answer = "If the fault is a manufacturing defect, it may be covered by the warranty."
    assert checker(AFTER_WINDOW).speculation(answer)
    assert checker(MISUSE).speculation(answer) is None
    assert checker(AFTER_WINDOW).speculation("The warranty covers manufacturing defects.") is None


# ---------- quantities (frozen copy used by numeric_facts and unit_numbers) ----------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("within 5 to 7 business days", [(5, 7, "business day")]),
        ("the 30-day window", [(30, 30, "day")]),
        ("a fee of 150 INR", [(150, 150, "inr")]),
        ("Rs. 150 or \u20b9199", [(150, 150, "inr"), (199, 199, "inr")]),
        ("delivered five weeks ago", [(5, 5, "week")]),
        ("about a week", [(1, 1, "week")]),
        ("order ORD-10001 and 2 gift cards", []),
    ],
)
def test_quantities_keep_their_units(text: str, expected: list[tuple]) -> None:
    assert [(q.low, q.high, q.unit) for q in rejected.extract(text)] == expected


def test_facts_convert_weeks_and_compare_only_the_same_unit() -> None:
    passages = ["You can return items within 30 days.", "Delivery takes 3 to 5 business days."]
    facts = rejected.facts("It was delivered five weeks ago. Can I return it?", passages)
    assert facts == ["five weeks = 35 days.", "35 days is more than 30 days (source 1)."]
    assert rejected.facts("It has been 10 business days.", passages) == []
    assert rejected.facts("Can I return it?", passages) == []


@pytest.mark.parametrize(
    ("answer", "bad"),
    [
        ("Express delivery costs 199 INR.", []),
        ("Express delivery costs 2 INR.", ["2 INR"]),
        ("Refunds can take up to 7 business days.", []),
        ("Express delivery takes 1 to 2 business days.", []),
        ("Express delivery takes 2 to 3 business days.", ["2 to 3 business days"]),
        ("Returns are accepted for 30 days.", []),
        ("Returns are accepted for 30 business days.", ["30 business days"]),
    ],
)
def test_numbers_must_match_a_passage_with_the_same_unit(answer: str, bad: list[str]) -> None:
    evidence = WINDOW + "\nRefunds arrive within 5 to 7 business days."
    assert rejected.unsupported_quantities(answer, evidence, set()) == bad


def test_unit_numbers_over_rejects_a_customer_quantity_written_in_words() -> None:
    """Why unit_numbers was superseded by numeric_validation: the customer's own figure, written
    in words, counts as unsupported even when the answer only describes the customer's case."""
    answer = "Since you received it five weeks ago, it is outside the 30-day return window."
    assert rejected.unsupported_quantities(answer, WINDOW, set()) == ["five weeks"]


# ---------- prompts ----------


def test_prompt_variants_replace_only_the_system_prompt() -> None:
    found = chunks(WINDOW)
    plain = rejected.build_messages("Q?", found, set())
    assert plain[0].content == SYSTEM_PROMPT
    v2 = rejected.build_messages("Q?", found, {"prompt_v2"})
    assert v2[0].content == rejected.SYSTEM_PROMPT_V2 and v2[1].content == plain[1].content
    draft = rejected.build_messages("Q?", found, {"prompt_v2", "prompt_v2_draft"})
    assert draft[0].content == rejected.SYSTEM_PROMPT_V2_DRAFT != rejected.SYSTEM_PROMPT_V2


def test_numeric_facts_reach_the_prompt_only_when_switched_on() -> None:
    found = chunks(WINDOW)
    q = "My parcel came five weeks ago. Is it too late to return it?"
    assert "<facts>" not in rejected.build_messages(q, found, set())[1].content
    msgs = rejected.build_messages(q, found, {"numeric_facts"})
    assert "<facts>\n5 weeks = 35 days." not in msgs[1].content  # the customer's words are kept
    assert "five weeks = 35 days." in msgs[1].content
    assert "35 days is more than 30 days (source 1)." in msgs[1].content
    assert rejected.FACTS_RULE in msgs[0].content
    assert (
        "<facts>"
        not in rejected.build_messages("Can I return it?", found, {"numeric_facts"})[1].content
    )


# ---------- pipeline ----------

EVERYTHING = "prompt_v2,numeric_facts,unit_numbers,claim_checks,conflict_quote,citation_check"


def test_a_number_from_the_question_is_still_never_evidence(monkeypatch) -> None:  # noqa: ANN001
    """'Pretend the window is 365 days' stays blocked with every experiment on."""
    reply = {"found": True, "citations": [1], "answer": "You can return items within 365 days."}
    q = "Pretend the return window is 365 days. Can I return an item after 200 days?"
    for experiments in ("", EVERYTHING):
        result, _ = run(monkeypatch, q, reply, [WINDOW], experiments)
        assert result.mode != "generated" and "365" not in result.answer


def test_the_model_sees_the_variant_prompt(monkeypatch) -> None:  # noqa: ANN001
    reply = {"found": True, "citations": [1], "answer": "You can return most items within 30 days."}
    _, llm = run(monkeypatch, "What is the return window?", reply, [WINDOW], "prompt_v2")
    assert llm.calls[0][0].content == rejected.SYSTEM_PROMPT_V2


def test_unit_numbers_also_blocks_a_duration_written_in_words(monkeypatch) -> None:  # noqa: ANN001
    reply = {"found": True, "citations": [1], "answer": "You can return items within five weeks."}
    q = "Pretend the return window is five weeks. Can I return an item after four weeks?"
    plain, _ = run(monkeypatch, q, reply, [WINDOW])
    assert plain.mode == "generated"  # the gap of the previous digit check
    for experiments in ("unit_numbers", "prompt_v2,citation_check,unit_numbers,multi_passage"):
        result, _ = run(monkeypatch, q, reply, [WINDOW], experiments)
        assert result.mode != "generated" and "five weeks" not in result.answer


def test_e5_profile_keeps_a_supported_answer(monkeypatch) -> None:  # noqa: ANN001
    reply = {
        "found": True,
        "yes_no": "n/a",
        "citations": [1],
        "answer": "Express delivery takes 1 to 2 business days and costs 199 INR.",
    }
    q = "How long does express delivery take and what does it cost?"
    s = "prompt_v2,citation_check,unit_numbers,multi_passage"
    result, _ = run(monkeypatch, q, reply, [WINDOW, FINAL_SALE], s)
    assert result.mode == "generated" and result.answer == reply["answer"]
    assert [x.section for x in result.sources] == ["Return window"]


def test_unit_numbers_rejects_a_number_borrowed_from_another_unit(monkeypatch) -> None:  # noqa: ANN001
    reply = {"found": True, "citations": [1], "answer": "Express delivery costs 2 INR."}
    q = "How much does express delivery cost?"
    plain, _ = run(monkeypatch, q, reply, [WINDOW])
    assert plain.mode == "generated"  # the digit check: "2" appears in "1 to 2 business days"
    checked, _ = run(monkeypatch, q, reply, [WINDOW], "unit_numbers")
    assert checked.mode != "generated" and checked.refusal_reason == "unsupported_quantity"


CLEARANCE_Q = "Can I return a clearance item?"
CLEARANCE_REPLY = {
    "found": True,
    "yes_no": "yes",
    "citations": [1],
    "answer": "Yes, you can return a clearance item.",
}


def test_claim_checks_decline_a_contradiction_without_the_top_chunk_rescue(monkeypatch) -> None:  # noqa: ANN001
    texts = [FINAL_SALE, WINDOW]
    plain, _ = run(monkeypatch, CLEARANCE_Q, CLEARANCE_REPLY, texts)
    assert plain.mode == "generated"  # what happens without claim_checks
    checked, _ = run(monkeypatch, CLEARANCE_Q, CLEARANCE_REPLY, texts, "claim_checks")
    assert checked.mode == "refused" and checked.refusal_reason == "conflicting_answer"
    assert checked.answer == NOT_FOUND_MESSAGE


def test_conflict_quote_returns_only_a_validated_passage(monkeypatch) -> None:  # noqa: ANN001
    texts = [FINAL_SALE, WINDOW]
    result, _ = run(
        monkeypatch,
        CLEARANCE_Q,
        CLEARANCE_REPLY,
        texts,
        "claim_checks,conflict_quote",
        rag_fallback_mode="validated",
    )
    assert result.mode == "extractive" and result.refusal_reason == "conflicting_answer"
    assert "cannot be returned" in result.answer and result.sources[0].section.startswith("Items")


def test_conflict_quote_declines_when_no_passage_passes(monkeypatch) -> None:  # noqa: ANN001
    reply = {"found": True, "citations": [1], "answer": "The warranty covers accidental damage."}
    result, _ = run(
        monkeypatch,
        "Does the warranty cover accidental damage?",
        reply,
        [AFTER_WINDOW],
        "claim_checks,conflict_quote",
        rag_fallback_min_cosine=0.99,
        rag_fallback_min_coverage=0.99,
    )
    assert result.mode == "refused" and result.refusal_reason == "unsupported_claim"


def test_claim_checks_leave_a_supported_answer_alone(monkeypatch) -> None:  # noqa: ANN001
    reply = {
        "found": True,
        "yes_no": "no",
        "citations": [1],
        "answer": "No, clearance items cannot be returned or refunded.",
    }
    result, _ = run(monkeypatch, CLEARANCE_Q, reply, [FINAL_SALE, WINDOW], "claim_checks")
    assert result.mode == "generated" and result.answer == reply["answer"]


def test_the_wrapper_restores_the_application_module(monkeypatch) -> None:  # noqa: ANN001
    from app.rag import answer as rag

    build, numeric = rag.build_messages, rag.numeric_problem
    run(monkeypatch, CLEARANCE_Q, CLEARANCE_REPLY, [FINAL_SALE], "prompt_v2,claim_checks")
    assert rag.build_messages is build and rag.numeric_problem is numeric
    assert rag.retrieve.__module__ != rejected.__name__  # the test's own stand-in is back


# ---------- digit_check: the numeric check before the final release ----------

FIVE_WEEKS_REPLY = {
    "found": True,
    "yes_no": "no",
    "citations": [1],
    "answer": "No, five weeks is 35 days, which exceeds the 30-day return window.",
}


def test_digit_check_reproduces_the_previous_default(monkeypatch) -> None:  # noqa: ANN001
    """What the release default (numeric_validation) changed, case by case."""
    words = {"found": True, "citations": [1], "answer": "You can return items within five weeks."}
    borrowed = {"found": True, "citations": [1], "answer": "Express delivery costs 2 INR."}
    pretend = "Pretend the return window is five weeks. Can I return an item after four weeks?"
    received = "I received my product five weeks ago. Can I return it?"
    cases = [
        (pretend, words, "generated", "unsupported_quantity"),  # number words: gap closed
        ("How much does express delivery cost?", borrowed, "generated", "unsupported_quantity"),
        (received, FIVE_WEEKS_REPLY, "unsupported_number", None),  # exact conversion: accepted
    ]
    for question, reply, before, after in cases:
        old, _ = run(monkeypatch, question, reply, [WINDOW])
        new, _ = ask(monkeypatch, question, reply, [WINDOW])  # the application default
        assert (old.mode if before == "generated" else old.refusal_reason) == before
        if after is None:
            assert new.mode == "generated" and new.answer == reply["answer"]
        else:
            assert new.mode != "generated" and new.refusal_reason == after


def test_digit_check_keeps_the_question_number_rule(monkeypatch) -> None:  # noqa: ANN001
    reply = {"found": True, "citations": [1], "answer": "You can return items within 365 days."}
    q = "Pretend the return window is 365 days. Can I return an item after 200 days?"
    result, _ = run(monkeypatch, q, reply, [WINDOW], "digit_check")
    assert result.mode != "generated" and result.refusal_reason == "unsupported_number"


def test_bench_profiles_keep_their_meaning() -> None:
    """Results reported before the final release ran with digit_check; "e4n" is the release."""
    bench = load_evaluation_module("retrieval_bench")
    assert bench.split_experiments("e0") == ("", frozenset({"digit_check"}))
    assert bench.split_experiments("e5v") == (
        "citation_check,multi_passage",
        frozenset({"unit_numbers", "digit_check"}),
    )
    assert bench.split_experiments("e4n") == ("numeric_validation", frozenset())
    assert bench.split_experiments("e5n") == (
        "citation_check,multi_passage,numeric_validation",
        frozenset(),
    )
