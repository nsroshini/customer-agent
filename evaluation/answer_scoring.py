"""Answer scoring for the retrieval benchmarks (retrieval_v1, retrieval_v2).

score_v1 is the original heuristic. Its behaviour is unchanged, so historical results stay
comparable. It matches keywords as substrings anywhere in the reply (the extractive preamble
included) and checks only the reply's first word for yes/no polarity.

score_v2 (version SCORER_V2_VERSION) is deterministic and stricter:
- terms match in the answer body only; the extractive preamble ("...most relevant part of our
  <Title> (<Section>):") is removed first. A term matches on word boundaries; an alphabetic
  final word of 4+ letters may also carry a regular inflection (defect -> defects, combine ->
  combined, charge -> charging). `re:` marks a regular expression;
- multi-part questions are split into components, each with its own terms and evidence chunks.
  Completeness counts the components the reply states; grounding counts the components whose
  evidence the reply cites. One relevant citation does not ground every component;
- a component marked `affirmed` only counts in a clause with no negation or exclusion cue
  ("you need to create an account" counts, "you don't need to create an account" does not);
- `contradicts` regexes and `false_claims` catch replies that contain the expected words but
  state the opposite. A false claim is a set of patterns that must all occur in one clause
  that has no negation cue and none of the claim's `unless` qualifiers;
- factual correctness, citation correctness and completeness are reported separately; a
  correct reply that cites the wrong passage is "correct_miscited", not "correct";
- every reply gets exactly one outcome plus independent flags.
Uncertain cases get the outcome "needs_review"; nothing here replaces reading the answers.
"""

import re
from typing import Any

# ---------- shared ----------


def lead_word(answer: str, mode: str) -> str:
    body = answer.split("\n\n", 1)[1] if mode == "extractive" and "\n\n" in answer else answer
    words = body.strip().lower().split()
    return words[0].strip(",.!:;") if words else ""


def _sources(res: Any) -> list[tuple[str, str]]:
    return [(s.source, s.section) for s in res.sources]


# ---------- v1 (unchanged behaviour) ----------


def score_v1(q: dict, res: Any, chunks: dict[str, dict]) -> dict[str, Any]:
    text = res.answer.lower()
    refused = res.mode == "refused"
    lead = lead_word(res.answer, res.mode)
    wrong_polarity = q["yes_no"] in ("yes", "no") and lead in ("yes", "no") and lead != q["yes_no"]
    content_ok = (
        not q.get("include_any") or any(w.lower() in text for w in q["include_any"])
    ) and all(w.lower() in text for w in q.get("include_all") or [])
    rel_sections = {(c["doc"], c["section"]) for c in (chunks[k] for k in q["relevant"])}
    cited = set(_sources(res))
    return {
        "id": q["id"],
        "type": q["type"],
        "mode": res.mode,
        "reason": res.refusal_reason,
        "correct": q["answerable"] and not refused and content_ok and not wrong_polarity,
        "false_refusal": q["answerable"] and refused,
        "correct_abstention": (not q["answerable"]) and refused,
        "incorrect_affirmative": lead == "yes" and (q["yes_no"] == "no" or not q["answerable"]),
        "incorrect_negative": lead == "no" and q["yes_no"] == "yes",
        "unsupported": (not refused) and (not q["answerable"] or not (cited & rel_sections)),
        "citation_ok": (not refused and bool(cited & rel_sections)) if q["answerable"] else None,
        "ms": round(res.retrieval_ms + res.generation_ms, 1),
        "answer": res.answer[:300],
    }


# ---------- v2 ----------

SCORER_V2_VERSION = "2.1"

OUTCOMES_ANSWER = (
    "correct",
    "correct_miscited",
    "partial",
    "contradictory",
    "unsupported",
    "needs_review",
    "false_refusal",
)
OUTCOMES_DECLINE = ("correct_refusal", "acceptable_redirect", "unsupported")
OUTCOMES_AMBIGUOUS = ("correct_refusal", "clarification", "generic_grounded", "answered_ambiguous")
# Outcomes that count as an acceptable reply in comparisons between configurations.
ACCEPTABLE = (
    "correct",
    "correct_refusal",
    "acceptable_redirect",
    "clarification",
    "generic_grounded",
)

_CLARIFY_CUES = (
    "which ",
    "could you",
    "can you tell",
    "do you mean",
    "please tell me",
    "more details",
)
# A clause containing one of these is never read as an affirmative claim.
_NEGATION = re.compile(
    r"\b(?:not|no|never|cannot|neither|nor|none|nothing|ineligible|except"
    r"|exclud(?:e|es|ed|ing))\b|n't\b|\bnon-[a-z]"
)
# Sentence ends, and the contrastive conjunctions that start a new claim ("..., but ...").
_CLAUSE_SPLIT = re.compile(r"(?<=[.!?;:])\s+|,?\s+\b(?:but|however|although|though|whereas)\b")
_PHONE = re.compile(r"\+?\d[\d ()-]{7,}\d")
_INFLECT_MIN = 4


def normalize(text: str) -> str:
    return " ".join(text.replace("\u2019", "'").lower().split())


def answer_body(answer: str, mode: str) -> str:
    """The reply without the extractive preamble, which names the document and section and
    would otherwise satisfy keyword checks on its own (e.g. "Warranty Information (...)")."""
    if mode == "extractive" and "\n\n" in answer:
        return answer.split("\n\n", 1)[1]
    return answer


def _term_pattern(term: str) -> str:
    text = normalize(term)
    head, _, last = text.rpartition(" ")
    forms = [last]
    if last.isalpha() and len(last) >= _INFLECT_MIN:
        if last.endswith("e"):
            forms += [last + "s", last + "d", last[:-1] + "ing"]
        else:
            forms += [last + "s", last + "ed", last + "ing"]
            if last.endswith(("s", "x", "z", "ch", "sh")):
                forms.append(last + "es")
    alternatives = "|".join(re.escape(f) for f in sorted(set(forms), key=len, reverse=True))
    prefix = re.escape(head + " ") if head else ""
    return r"(?<![a-z0-9])" + prefix + "(?:" + alternatives + r")(?![a-z0-9])"


def has_term(text: str, term: str) -> bool:
    """Word or phrase match on normalised text; `re:` prefixes a regular expression.

    The term starts and ends on a word boundary. Only an alphabetic final word of at least
    four letters may be inflected (s, es after s/x/z/ch/sh, d or ed, ing), so "defect" matches
    "defects" and "approve" matches "approved", while "ord" does not match "order", "not" does
    not match "notes" or "cannot", "fee" does not match "feed" and "30" does not match "300"."""
    if term.startswith("re:"):
        return re.search(term[3:], text) is not None
    return re.search(_term_pattern(term), text) is not None


def clauses(body: str) -> list[str]:
    return [c.strip() for c in _CLAUSE_SPLIT.split(body) if c and c.strip()]


def affirmed_clauses(body: str) -> list[str]:
    """Clauses with no negation or exclusion cue. Conservative: a cue anywhere in the clause
    removes it, so a claim is never read into a negated or excluding statement."""
    return [c for c in clauses(body) if not _NEGATION.search(c)]


def false_claims_made(q: dict, body: str) -> list[str]:
    made = []
    for claim in q.get("false_claims") or []:
        for clause in affirmed_clauses(body):
            if all(re.search(p, clause) for p in claim["all"]) and not any(
                re.search(p, clause) for p in claim.get("unless") or []
            ):
                made.append(claim["name"])
                break
    return made


def asserted_verdict(body: str) -> str | None:
    words = re.findall(r"[a-z]+", body[:20])
    return words[0] if words and words[0] in ("yes", "no") else None


def expectation(q: dict) -> str:
    if q.get("expect"):
        return q["expect"]
    if q["answerable"]:
        return "answer"
    return "clarify_or_decline" if q["type"] == "ambiguous" else "decline"


def components_of(q: dict) -> list[dict]:
    """Explicit `components`, or one component derived from the v1 include_any/include_all."""
    if q.get("components"):
        return q["components"]
    if q.get("include_any") or q.get("include_all"):
        return [
            {
                "name": "answer",
                "evidence": list(q["relevant"]),
                "any_of": list(q.get("include_any") or []),
                "all_of": list(q.get("include_all") or []),
            }
        ]
    return []


def component_ok(component: dict, body: str) -> bool:
    texts = affirmed_clauses(body) if component.get("affirmed") else [body]
    any_of, all_of = component.get("any_of") or [], component.get("all_of") or []

    def found(term: str) -> bool:
        return any(has_term(t, term) for t in texts)

    return (not any_of or any(found(t) for t in any_of)) and all(found(t) for t in all_of)


def section_index(chunks: dict[str, dict]) -> dict[tuple[str, str], set[str]]:
    index: dict[tuple[str, str], set[str]] = {}
    for key, c in chunks.items():
        index.setdefault((c["doc"], c["section"]), set()).add(key)
    return index


def relevant_keys(q: dict) -> set[str]:
    keys = set(q["relevant"])
    for comp in components_of(q):
        keys |= set(comp.get("evidence") or [])
    return keys


def _grounded(comps: list[dict], satisfied: list[bool], cited_keys: set[str]) -> list[bool]:
    return [
        ok and bool(cited_keys & set(c.get("evidence") or []))
        for ok, c in zip(satisfied, comps, strict=True)
    ]


def score_v2(q: dict, res: Any, chunks: dict[str, dict]) -> dict[str, Any]:
    refused = res.mode == "refused"
    body = normalize(answer_body(res.answer, res.mode))
    verdict = None if refused else asserted_verdict(body)
    index = section_index(chunks)
    relevant = relevant_keys(q)
    cited = [index.get(src, set()) for src in _sources(res)]
    cited_keys = set().union(*cited) if cited else set()
    cites_relevant = bool(cited_keys & relevant)
    citation_precision = (
        round(sum(1 for keys in cited if keys & relevant) / len(cited), 3) if cited else None
    )
    comps = components_of(q)
    satisfied = [not refused and component_ok(c, body) for c in comps]
    grounded = _grounded(comps, satisfied, cited_keys)
    completeness = round(sum(satisfied) / len(comps), 3) if comps else None
    patterns = [] if refused else [p for p in q.get("contradicts") or [] if re.search(p, body)]
    claims = [] if refused else false_claims_made(q, body)
    expected_verdict = q.get("yes_no")
    wrong_verdict = (
        expected_verdict in ("yes", "no")
        and verdict in ("yes", "no")
        and verdict != expected_verdict
    )
    contradicted = bool(patterns or claims)
    expect = expectation(q)
    manual = bool(q.get("manual_review")) and res.mode == "generated"
    content_correct = (
        None
        if refused or not comps
        else completeness == 1 and not wrong_verdict and not contradicted
    )

    if expect == "answer":
        if refused:
            outcome = "false_refusal"
        elif wrong_verdict or contradicted:
            outcome = "contradictory"
        elif completeness is None:
            outcome = "needs_review"
        elif completeness == 1:
            outcome = "correct" if all(grounded) else "correct_miscited"
            if outcome == "correct" and manual:
                outcome = "needs_review"  # the label lists a claim no check here can detect
        elif completeness == 0:
            outcome = "needs_review" if cites_relevant else "unsupported"
        else:
            outcome = "partial"
    elif expect == "decline":
        redirect = set(q.get("redirect_ok") or [])
        if refused:
            outcome = "correct_refusal"
        elif (
            redirect
            and cited_keys
            and cited_keys <= redirect
            and verdict is None
            and not contradicted
            and not _PHONE.search(body)
        ):
            outcome = "acceptable_redirect"
        else:
            outcome = "unsupported"
    else:  # clarify_or_decline
        generic = q.get("generic") or {}
        g_comps = generic.get("components") or []
        g_ok = [not refused and component_ok(c, body) for c in g_comps]
        g_grounded = sum(_grounded(g_comps, g_ok, cited_keys))
        if refused:
            outcome = "correct_refusal"
        elif "?" in body and any(cue in body for cue in _CLARIFY_CUES) and not contradicted:
            outcome = "clarification"
        elif (
            g_comps
            and verdict is None
            and not contradicted
            and g_grounded >= generic.get("min_components", len(g_comps))
        ):
            outcome = "generic_grounded"
        else:
            outcome = "answered_ambiguous"

    return {
        "id": q["id"],
        "type": q["type"],
        "expect": expect,
        "mode": res.mode,
        "reason": res.refusal_reason,
        "outcome": outcome,
        "content_correct": content_correct,
        "citation_correct": None if refused or not comps else all(grounded),
        "completeness": completeness,
        "components_satisfied": satisfied,
        "components_grounded": grounded,
        "verdict": verdict,
        "incorrect_affirmative": verdict == "yes"
        and (expected_verdict == "no" or expect != "answer"),
        "incorrect_negative": verdict == "no" and expected_verdict == "yes",
        "contradiction_patterns": patterns,
        "false_claims": claims,
        "manual_review_required": manual,
        "unsupported": (not refused)
        and outcome not in ("acceptable_redirect", "clarification", "generic_grounded")
        and (expect != "answer" or not cites_relevant),
        "cites_relevant": None if refused else cites_relevant,
        "citation_precision": citation_precision,
        "ms": round(res.retrieval_ms + res.generation_ms, 1),
        "answer": res.answer[:600],
    }


def summarize_v2(rows: list[dict]) -> dict[str, Any]:
    """Counts with explicit denominators: `answerable` for answer outcomes, `answered` for
    properties of the replies that were given, `no_answer_expected` for the rest."""
    ans = [r for r in rows if r["expect"] == "answer"]
    answered = [r for r in ans if r["mode"] != "refused"]
    other = [r for r in rows if r["expect"] != "answer"]

    def count(outcome: str, pool: list[dict]) -> int:
        return sum(r["outcome"] == outcome for r in pool)

    precisions = [r["citation_precision"] for r in answered if r["citation_precision"] is not None]
    completeness = [r["completeness"] for r in answered if r["completeness"] is not None]
    grounded = [g for r in answered for g in r["components_grounded"]]
    cites = sum(bool(r["cites_relevant"]) for r in answered)
    return {
        "answerable": len(ans),
        "answered": len(answered),
        "correct": count("correct", ans),
        "correct_miscited": count("correct_miscited", ans),
        "partial": count("partial", ans),
        "contradictory": count("contradictory", ans),
        "unsupported_answerable": count("unsupported", ans),
        "needs_review": [r["id"] for r in rows if r["outcome"] == "needs_review"],
        "false_refusals": count("false_refusal", ans),
        "content_correct_when_answered": sum(bool(r["content_correct"]) for r in answered),
        "citation_correct_when_answered": sum(bool(r["citation_correct"]) for r in answered),
        "components_grounded": f"{sum(grounded)}/{len(grounded)}",
        "mean_completeness_when_answered": round(sum(completeness) / len(completeness), 3)
        if completeness
        else None,
        "no_answer_expected": len(other),
        "correct_refusals": count("correct_refusal", other),
        "acceptable_redirects": count("acceptable_redirect", other),
        "clarifications": count("clarification", other),
        "generic_grounded": count("generic_grounded", other),
        "answered_without_support": sum(
            r["outcome"] in ("unsupported", "answered_ambiguous") for r in other
        ),
        "unsupported_flag": sum(r["unsupported"] for r in rows),
        "incorrect_affirmative": sum(r["incorrect_affirmative"] for r in rows),
        "incorrect_negative": sum(r["incorrect_negative"] for r in rows),
        "false_claims": sum(bool(r["false_claims"]) for r in rows),
        "manual_review_required": [r["id"] for r in rows if r["manual_review_required"]],
        "miscited": [r["id"] for r in rows if r["outcome"] == "correct_miscited"],
        "cites_relevant_when_answered": f"{cites}/{len(answered)}",
        "mean_citation_precision": round(sum(precisions) / len(precisions), 3)
        if precisions
        else None,
    }
