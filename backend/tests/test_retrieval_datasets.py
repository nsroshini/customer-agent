"""Integrity of the retrieval benchmark datasets (retrieval_v1 and retrieval_v2, both frozen).

Held-out queries are only checked in aggregate (hashes and split separation). No test reads,
prints or matches individual held-out questions or labels: they are reserved for Phase 3.
"""

import hashlib
import importlib.util
import json
import re
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.rag.chunking import chunk_document, parse_markdown
from app.rag.safety import clean_text

REPO = Path(__file__).resolve().parents[2]
DATASETS = REPO / "evaluation" / "datasets"
V1_SHA16 = "fa896c89aebaf40a"  # retrieval_v1 as frozen on 2026-12-17
V2_SHA16 = "be091f6f6e32a207"  # retrieval_v2 as frozen on 2026-12-22 (Phase 1C)
V2_CANDIDATE_SHA16 = "ae0b03aa36b5f362"  # the Phase 1C candidate, before post-observation fixes


def _load_scoring():  # noqa: ANN202
    spec = importlib.util.spec_from_file_location(
        "answer_scoring", REPO / "evaluation" / "answer_scoring.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scoring = _load_scoring()
V1_RAW = (DATASETS / "retrieval_v1.json").read_bytes()
V2_RAW = (DATASETS / "retrieval_v2.json").read_bytes()
V1 = json.loads(V1_RAW)
V2 = json.loads(V2_RAW)
V2_DEV = [q for q in V2["queries"] if q["split"] == "dev"]


def _sha16(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()[:16]


def _heldout_digest(data: dict) -> str:
    held = [q for q in data["queries"] if q["split"] == "heldout"]
    return hashlib.sha256(json.dumps(held, sort_keys=True).encode()).hexdigest()


@pytest.fixture(scope="module")
def corpus() -> dict[tuple[str, int], str]:
    s = get_settings()
    texts = {}
    for path in sorted(s.kb_docs_dir.iterdir()):
        doc = parse_markdown(clean_text(path.read_text(encoding="utf-8")), path.stem)
        for c in chunk_document(doc, s.rag_chunk_max_words):
            texts[(path.name, c.index)] = c.text
    return texts


def _body(corpus: dict, key: str) -> str:
    c = V2["chunks"][key]
    return scoring.normalize(corpus[(c["doc"], c["idx"])].split("\n", 1)[1])


def test_frozen_datasets_are_unchanged() -> None:
    assert _sha16(V1_RAW) == V1_SHA16
    assert _sha16(V2_RAW) == V2_SHA16
    assert V2["based_on"]["sha256_16"] == V1_SHA16
    assert V2["candidate_history"][0]["sha256_16"] == V2_CANDIDATE_SHA16
    assert V2["scorer"]["version"] == scoring.SCORER_V2_VERSION


def test_v2_heldout_split_is_v1_unchanged() -> None:
    """Compared by digest only, so a failure shows no held-out content."""
    same = _heldout_digest(V1) == _heldout_digest(V2)
    count = sum(q["split"] == "heldout" for q in V2["queries"])
    assert same and count == 52


def test_post_observation_changes_touch_dev_only() -> None:
    dev_ids = {q["id"] for q in V2_DEV}
    assert {c["id"] for c in V2["post_observation_changes"]} <= dev_ids
    assert {c["id"] for c in V2["changes_from_v1"]} <= dev_ids
    assert all(c["reason"] and c["decided_by"] for c in V2["post_observation_changes"])


@pytest.mark.parametrize("data", [V1, V2], ids=["v1", "v2"])
def test_registry_matches_the_corpus(data: dict, corpus: dict) -> None:
    for key, c in data["chunks"].items():
        text = corpus[(c["doc"], c["idx"])]
        assert hashlib.sha256(text.encode()).hexdigest()[:12] == c["sha"], key
        assert text.split("\n", 1)[0].endswith(c["section"]), key


@pytest.mark.parametrize("data", [V1, V2], ids=["v1", "v2"])
def test_ids_unique_and_splits_separate_by_intent_group(data: dict) -> None:
    ids = [q["id"] for q in data["queries"]]
    splits: dict[str, set[str]] = {}
    for q in data["queries"]:
        splits.setdefault(q["group"], set()).add(q["split"])
    straddling = sum(len(s) > 1 for s in splits.values())
    assert len(ids) == len(set(ids)) and straddling == 0
    assert {q["split"] for q in data["queries"]} == {"dev", "heldout"}


def test_v2_dev_labels_resolve_and_expectations_are_consistent() -> None:
    for q in V2_DEV:
        keys = set(q["relevant"]) | set(q.get("redirect_ok") or [])
        for comp in scoring.components_of(q) + (q.get("generic") or {}).get("components", []):
            keys |= set(comp["evidence"])
        assert keys <= set(V2["chunks"]), q["id"]
        assert q["answerable"] == bool(q["relevant"]), q["id"]
        expect = scoring.expectation(q)
        assert expect in ("answer", "decline", "clarify_or_decline"), q["id"]
        assert (expect == "answer") == q["answerable"], q["id"]
        assert q.get("yes_no") in ("yes", "no", None), q["id"]
        for pattern in q.get("contradicts") or []:
            re.compile(pattern)
        for claim in q.get("false_claims") or []:
            assert claim["name"] and claim["all"], q["id"]


def test_v2_components_are_satisfiable_by_their_evidence(corpus: dict) -> None:
    """Every component (and every generic-reply component) can be met by quoting one of its
    evidence chunks, so a correct extractive answer can score as correct."""
    for q in V2_DEV:
        comps = scoring.components_of(q) + (q.get("generic") or {}).get("components", [])
        for comp in comps:
            bodies = [_body(corpus, k) for k in comp["evidence"]]
            assert any(scoring.component_ok(comp, b) for b in bodies), (q["id"], comp["name"])


def test_v2_contradiction_checks_never_fire_on_the_supporting_passages(corpus: dict) -> None:
    """A `contradicts` regex or a false claim that fired on the policy text itself would mark
    correct quotes wrong."""
    for q in V2_DEV:
        keys = scoring.relevant_keys(q) | {
            k for c in (q.get("generic") or {}).get("components", []) for k in c["evidence"]
        }
        for key in keys:
            body = _body(corpus, key)
            hits = [p for p in q.get("contradicts") or [] if re.search(p, body)]
            assert not hits, (q["id"], key, hits)
            assert not scoring.false_claims_made(q, body), (q["id"], key)


def test_v2_dev_composition() -> None:
    assert len(V2_DEV) == 73
    new = [q for q in V2_DEV if int(q["id"][1:]) > 100]
    assert len(new) == 41 and all(q.get("expect") for q in new)


def test_recorded_model_outputs_hold_dev_questions_only() -> None:
    """evaluation/recordings/ replays the Phase 1E model outputs. Every recorded question must be
    a dev question; held-out text is compared by hash only and never reported."""

    def norm(text: str) -> str:
        return " ".join(text.split()).lower()

    dev = {norm(q["q"]) for q in V2_DEV}
    heldout = {
        hashlib.sha256(norm(q["q"]).encode()).hexdigest()
        for q in V2["queries"]
        if q["split"] != "dev"
    }
    files = sorted((REPO / "evaluation" / "recordings").rglob("*.json"))
    assert files
    calls = [c for f in files for c in json.loads(f.read_text(encoding="utf-8")).values()]
    leaked = sum(hashlib.sha256(norm(c["q"]).encode()).hexdigest() in heldout for c in calls)
    assert leaked == 0, f"{leaked} recorded calls hold held-out questions"
    assert all(norm(c["q"]) in dev for c in calls)
