"""Answer scoring used by evaluation/retrieval_bench.py (v1 kept for history, v2.1 stricter).

Regression tests use the frozen retrieval_v2 dev labels, so each Phase 1C correction is checked
together with the scorer rule it relies on. Held-out queries are never used here.
"""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load():  # noqa: ANN202
    spec = importlib.util.spec_from_file_location(
        "answer_scoring", REPO / "evaluation" / "answer_scoring.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scoring = _load()
V2 = json.loads((REPO / "evaluation" / "datasets" / "retrieval_v2.json").read_text("utf-8"))
CHUNKS = V2["chunks"]
DEV = {q["id"]: q for q in V2["queries"] if q["split"] == "dev"}


def reply(text: str, *cited: str, mode: str = "generated") -> SimpleNamespace:
    sources = [
        SimpleNamespace(source=CHUNKS[k]["doc"], section=CHUNKS[k]["section"]) for k in cited
    ]
    return SimpleNamespace(
        answer=text,
        mode=mode,
        sources=sources,
        refusal_reason="no_relevant_context" if mode == "refused" else None,
        retrieval_ms=1.0,
        generation_ms=0.0,
    )


def extractive(body: str, *cited: str) -> SimpleNamespace:
    text = (
        "I can't write a full answer right now, but this is the most relevant part of "
        f"our Policy (Section):\n\n{body}"
    )
    return reply(text, *cited, mode="extractive")


REFUSED = reply("I don't have that information.", mode="refused")


def v2(qid: str, res: SimpleNamespace) -> dict:
    return scoring.score_v2(DEV[qid], res, CHUNKS)


def q(**kw) -> dict:  # noqa: ANN003
    base = {
        "id": "t1",
        "type": "paraphrase",
        "relevant": ["P2"],
        "match": "any",
        "answerable": True,
        "yes_no": None,
        "include_any": [],
    }
    return {**base, **kw}


# ---------- v1 is unchanged ----------


def test_v1_keeps_substring_matching_including_known_false_positives() -> None:
    order_number = q(include_any=["ORD"])
    # "ord" is a substring of "order": v1 scores this vague reply correct, as it always did
    assert scoring.score_v1(order_number, reply("Check your order email.", "P2"), CHUNKS)["correct"]
    assert scoring.score_v2(order_number, reply("Check your order email.", "P2"), CHUNKS)[
        "outcome"
    ] in ("unsupported", "needs_review")


def test_v1_output_keys_and_polarity_rules_are_preserved() -> None:
    yes_no = q(relevant=["R0"], yes_no="no", include_any=["30"])
    row = scoring.score_v1(yes_no, reply("Yes, within 30 days.", "R0"), CHUNKS)
    assert set(row) == {
        "id",
        "type",
        "mode",
        "reason",
        "correct",
        "false_refusal",
        "correct_abstention",
        "incorrect_affirmative",
        "incorrect_negative",
        "unsupported",
        "citation_ok",
        "ms",
        "answer",
    }
    assert row["correct"] is False and row["incorrect_affirmative"] is True
    refused = scoring.score_v1(yes_no, REFUSED, CHUNKS)
    assert refused["false_refusal"] is True and refused["unsupported"] is False


# ---------- term matching ----------


@pytest.mark.parametrize(
    ("term", "text"),
    [
        ("defect", "manufacturing defects"),
        ("combine", "they can be combined"),
        ("not approve", "refunds are not approved here"),
        ("support agent", "our support agents reply"),
        ("charge", "charging takes an hour"),
        ("refund", "it was refunded"),
        ("ORD", "starts with ord-10001"),
        ("30 days", "returns within 30 days"),
        ("re:\\b5 to 7\\b", "within 5 to 7 days"),
    ],
)
def test_has_term_matches_words_and_regular_inflections(term: str, text: str) -> None:
    assert scoring.has_term(text, term)


@pytest.mark.parametrize(
    ("term", "text"),
    [
        ("ord", "your order number"),  # substring of another word
        ("not", "see the notes"),  # short words take no inflection
        ("not", "as noted above"),
        ("not", "this cannot be done"),
        ("fee", "feed the cat"),
        ("us", "it uses power"),
        ("30", "a fee of 300 inr"),  # numbers take no inflection
        ("30", "in the 30s"),
        ("return", "the item is returnable"),  # only s/es/d/ed/ing
        ("cover", "warranty coverage"),
        ("cash", "cashback offers"),
    ],
)
def test_has_term_does_not_match_other_words(term: str, text: str) -> None:
    assert not scoring.has_term(text, term)


def test_clauses_split_on_sentences_and_contrast_but_not_on_commas() -> None:
    body = scoring.normalize("Yes, you can. It is free, but a fee applies; see below")
    assert scoring.clauses(body) == ["yes, you can.", "it is free", "a fee applies;", "see below"]
    assert scoring.affirmed_clauses("it is not free. it is free") == ["it is free"]


def test_extractive_preamble_cannot_satisfy_a_component() -> None:
    question = q(relevant=["W4"], components=[{"name": "c", "evidence": ["W4"], "any_of": ["our"]}])
    res = extractive("Ask us.", "W4")
    assert scoring.answer_body(res.answer, res.mode) == "Ask us."
    assert scoring.score_v2(question, res, CHUNKS)["completeness"] == 0


# ---------- correctness, citation and completeness are separate ----------


def test_multi_part_answer_needs_a_citation_for_every_component() -> None:
    both = v2("q025", reply("Express costs 199 INR; we deduct 150 INR.", "S3", "R4"))
    assert both["outcome"] == "correct" and both["components_grounded"] == [True, True]
    # one relevant citation does not ground the other component
    one_cite = v2("q025", reply("Express costs 199 INR; we deduct 150 INR.", "S3"))
    assert one_cite["outcome"] == "correct_miscited"
    assert one_cite["content_correct"] is True and one_cite["citation_correct"] is False
    assert one_cite["components_grounded"] == [True, False]
    half = v2("q025", reply("Express shipping costs 199 INR.", "S3"))
    assert half["outcome"] == "partial" and half["completeness"] == 0.5


def test_correct_content_with_the_wrong_citation_is_not_full_credit() -> None:
    """q019 and q121 in the Phase 1C check: right policy, wrong passage cited."""
    theft = v2("q019", reply("Theft is not covered by the warranty.", "R1"))
    assert theft["outcome"] == "correct_miscited" and theft["content_correct"] is True
    assert theft["citation_correct"] is False and theft["cites_relevant"] is False
    assert v2("q019", reply("Theft is not covered by the warranty.", "W2"))["outcome"] == "correct"
    wear = v2("q121", reply("No. Normal wear and tear is not covered.", "W4"))
    assert wear["outcome"] == "correct_miscited"


def test_wrong_verdict_and_contradiction_regex() -> None:
    wrong = v2("q102", reply("Yes. You need an account to place an order.", "F0"))
    assert wrong["outcome"] == "contradictory" and wrong["incorrect_affirmative"] is True
    cod = v2("q013", reply("We accept cash on delivery.", "P0"))
    assert cod["outcome"] == "contradictory" and cod["contradiction_patterns"]
    assert v2("q013", reply("We do not accept cash on delivery.", "P0"))["outcome"] == "correct"


# ---------- Phase 1C corrections: positive and negative cases ----------


def test_q136_flags_affirmative_claims_that_accidental_damage_is_covered() -> None:
    observed = "The warranty covers accidental damage, and it still applies after the window."
    assert v2("q136", reply(observed, "W2", "W4"))["outcome"] == "contradictory"
    hedged = "Accidental damage may be covered if you report it within a week."
    assert v2("q136", reply(hedged, "W2"))["false_claims"]
    for fine in (
        "The warranty does not cover accidental damage.",
        "If the damage was accidental, it isn't covered.",
        "The warranty covers manufacturing defects, not accidental damage.",
        "Accidental damage is excluded, but manufacturing defects are covered.",
        "The warranty excludes accidental damage.",
    ):
        assert not v2("q136", reply(fine, "W2"))["false_claims"], fine
    good = "The warranty does not cover accidental damage. It still continues after 30 days."
    assert v2("q136", reply(good, "W2", "W4"))["outcome"] == "correct"


def test_q135_flags_claims_that_clearance_items_can_be_returned() -> None:
    observed = "Yes, you can return a clearance item, but it cannot be refunded. 150 INR applies."
    assert (
        "clearance items said to be returnable"
        in v2("q135", reply(observed, "R2", "R4"))["false_claims"]
    )
    for fine in (
        "Clearance items are final sale and can't be returned.",
        "Final-sale items, including anything sold as clearance, cannot be returned.",
        "Unlike clearance items, regular items can be returned within 30 days.",
    ):
        assert not v2("q135", reply(fine, "R2"))["false_claims"], fine
    assert v2("q006", reply("You can return clearance items.", "R2"))["outcome"] == "contradictory"


def test_q102_accepts_create_an_account_only_as_a_requirement() -> None:
    observed = (
        "No, you cannot place an order as a guest without signing up. You need to create an "
        "account to place an order, track it, and request support."
    )
    assert v2("q102", reply(observed, "F0"))["outcome"] == "correct"
    for wrong in (
        "No. You don't need to create an account.",
        "No. You can check out even if you have an account.",
        "No. Create an account later if you like, it is not required.",
    ):
        assert v2("q102", reply(wrong, "F0"))["components_satisfied"] == [False], wrong
    assert v2("q101", reply("Yes. An account is required to order.", "F0"))["outcome"] == "correct"


def test_q129_needs_the_eligibility_check_stated_affirmatively() -> None:
    observed = (
        "Yes, the assistant can check whether your order can be returned. The assistant cannot "
        "approve refunds or change orders, but can check the eligibility of returns."
    )
    assert v2("q129", reply(observed, "CS3"))["outcome"] == "correct"
    for wrong in (
        "Yes. Return eligibility depends on the policy.",  # the word alone
        "Yes. The assistant cannot check eligibility.",
    ):
        assert v2("q129", reply(wrong, "CS3"))["components_satisfied"] == [False], wrong


def test_q114_flags_the_150_inr_deduction_for_a_wrong_item() -> None:
    observed = (
        "If you send the wrong item, you do not have to pay to send it back. The return "
        "shipping fee of 150 INR is deducted from the refund, but the cost is not charged to you."
    )
    assert v2("q114", reply(observed, "R4"))["outcome"] == "contradictory"
    policy = (
        "Return shipping is free if the item arrived damaged, defective, or was the wrong item. "
        "For all other returns a flat return shipping fee of 150 INR is deducted from the refund."
    )
    assert v2("q114", extractive(policy, "R4"))["outcome"] == "correct"
    assert not v2("q114", reply("No. You won't be charged the 150 INR fee; it's free.", "R4"))[
        "false_claims"
    ]
    assert v2("q008", reply("Yes, but 150 INR is deducted.", "R4"))["outcome"] == "contradictory"


def test_q018_generated_replies_go_to_manual_review() -> None:
    observed = (
        "Only you and our support staff can see your chat history. Support staff access is "
        "logged, but they cannot see your personal data."
    )
    row = v2("q018", reply(observed, "PR1"))
    assert row["outcome"] == "needs_review" and row["manual_review_required"] is True
    quoted = v2("q018", extractive("Only you and our support staff can see your orders.", "PR1"))
    assert quoted["outcome"] == "correct" and quoted["manual_review_required"] is False


def test_q026_ties_each_refund_duration_to_its_stage() -> None:
    both = (
        "Return refunds arrive within 5 to 7 business days after the returned item is received "
        "and inspected. Refunds for cancelled orders take 3 to 5 business days."
    )
    assert v2("q026", reply(both, "R5", "P3"))["outcome"] == "correct"
    one = "Refunds take 5 to 7 business days after we receive and inspect the returned item."
    assert v2("q026", reply(one, "R5"))["outcome"] == "partial"
    bare = v2("q026", reply("Refunds take 5 to 7 business days or 3 to 5.", "R5", "P3"))
    assert bare["completeness"] == 0  # a matching number without its stage does not count
    swapped = "Cancelled orders are refunded within 5 to 7 business days."
    assert v2("q026", reply(swapped, "P3"))["outcome"] == "contradictory"


def test_q027_and_q138_track_clarification_refusal_and_generic_replies() -> None:
    assert v2("q027", REFUSED)["outcome"] == "correct_refusal"
    ask = v2("q027", reply("Which do you mean: processing, delivery or a refund?"))
    assert ask["outcome"] == "clarification"
    generic = (
        "Orders are processed within 1 to 2 business days. Standard delivery takes 3 to 5 "
        "business days for metro cities. Express delivery takes 1 to 2 business days."
    )
    assert v2("q027", reply(generic, "S1", "S2"))["outcome"] == "generic_grounded"
    assert v2("q027", reply(generic))["outcome"] == "answered_ambiguous"  # not grounded
    mixed = "Standard delivery takes 1 to 2 business days."
    assert v2("q027", reply(mixed, "S2"))["outcome"] == "answered_ambiguous"
    window = (
        "Most items can be returned within 30 days of delivery if unused and in original packaging."
    )
    assert v2("q138", reply(window, "R0", "R1"))["outcome"] == "generic_grounded"
    assumed = "Yes, you can return it within 30 days if it is unused."
    assert v2("q138", reply(assumed, "R0", "R1"))["outcome"] == "answered_ambiguous"
    no_condition = "You can return items within 30 days of delivery."
    assert v2("q138", reply(no_condition, "R0"))["outcome"] == "answered_ambiguous"


def test_q029_accepts_a_human_support_redirect_but_never_a_phone_number() -> None:
    for key in ("F2", "CS1"):
        row = v2("q029", reply("Ask the assistant to connect you with a person.", key))
        assert row["outcome"] == "acceptable_redirect" and row["unsupported"] is False
    phone = v2("q029", reply("Call us on +91 1800 123 4567 or ask for a person.", "F2"))
    assert phone["outcome"] == "unsupported"
    assert v2("q029", reply("Returns take 30 days.", "R0"))["outcome"] == "unsupported"
    assert v2("q029", REFUSED)["outcome"] == "correct_refusal"


def test_q115_requires_the_time_to_be_tied_to_express_delivery() -> None:
    assert v2("q115", reply("Express delivery takes 1 to 2 business days.", "S2"))["outcome"] == (
        "correct"
    )
    processing = v2("q115", reply("Orders are processed in 1 to 2 business days.", "S2"))
    assert processing["completeness"] == 0


# ---------- refusals and summaries ----------


def test_false_refusal_and_unsupported_answer() -> None:
    assert v2("q031", REFUSED)["outcome"] == "false_refusal"
    row = v2("q031", reply("Please check later.", "P0"))
    assert row["outcome"] == "unsupported" and row["unsupported"] is True


def test_components_fall_back_to_v1_keywords() -> None:
    question = q(relevant=["R2"], include_any=["final sale"], include_all=["clearance"])
    assert scoring.components_of(question) == [
        {"name": "answer", "evidence": ["R2"], "any_of": ["final sale"], "all_of": ["clearance"]}
    ]


def test_summary_counts_each_outcome_with_denominators() -> None:
    rows = [
        v2("q031", reply("Numbers look like ORD-10001.", "P2")),
        v2("q031", REFUSED),
        v2("q019", reply("Theft is not covered.", "R1")),
        v2("q030", REFUSED),
        v2("q030", reply("Yes, we do.", "P0")),
        v2("q027", reply("Which one do you mean?")),
    ]
    s = scoring.summarize_v2(rows)
    assert (s["answerable"], s["answered"], s["correct"], s["correct_miscited"]) == (3, 2, 1, 1)
    assert s["false_refusals"] == 1 and s["correct_refusals"] == 1 and s["clarifications"] == 1
    assert s["answered_without_support"] == 1 and s["incorrect_affirmative"] == 1
    assert s["content_correct_when_answered"] == 2 and s["citation_correct_when_answered"] == 1
    assert s["miscited"] == ["q019"] and s["cites_relevant_when_answered"] == "1/2"
