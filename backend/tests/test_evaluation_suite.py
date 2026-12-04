"""Checks on the Phase 10 evaluation suite itself: dataset size and coverage, independence from
the data used to build the system, fixture integrity, and the deterministic cases (rules,
authorization and direct tool calls), which must pass without any model."""

import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

from app.core.config import get_settings

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def ev():  # noqa: ANN201
    spec = importlib.util.spec_from_file_location("run_eval", REPO / "evaluation" / "run_eval.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_eval"] = module  # dataclasses resolve string annotations via sys.modules
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def data(ev):  # noqa: ANN001, ANN201
    return ev.load_dataset()


def test_size_and_coverage(ev, data) -> None:  # noqa: ANN001
    cases = data["cases"]
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids)), "duplicate case ids"
    assert len(ev.chat_questions(data)) >= 100
    cats = Counter(c["cat"] for c in cases)
    assert set(cats) == set(ev.CATEGORIES), cats
    assert all(n >= 10 for n in cats.values()), cats
    types = Counter(c["type"] for c in cases)
    assert set(types) == set(ev.TYPES), types
    for c in cases:
        assert c.get("expect"), c["id"]
        if c.get("kind", "chat") == "chat":
            assert ev.turns(c), c["id"]


def test_independent_from_tuning_data(ev, data) -> None:  # noqa: ANN001
    report = ev.overlap_report(data)
    assert report["tuning_texts"] > 80
    assert report["exact_duplicates"] == []
    assert report["near_duplicates"] == []


def test_fixture_and_reference_integrity(data) -> None:  # noqa: ANN001
    s = get_settings()
    docs = {p.name for p in s.kb_docs_dir.glob("*.md")}
    skus = {
        p["sku"]
        for p in json.loads((REPO / "data/sample_products/products.json").read_text("utf-8"))
    }
    seed_orders = json.loads((REPO / "data/sample_orders/orders.json").read_text("utf-8"))["orders"]
    numbers = [o["order_number"] for o in data["fixtures"]["orders"]]
    assert len(numbers) == len(set(numbers))
    assert not set(numbers) & {o["order_number"] for o in seed_orders}
    for o in data["fixtures"]["orders"]:
        assert re.fullmatch(r"ORD-\d{5,10}", o["order_number"])
        assert all(i["sku"] in skus for i in o["items"])
    for c in data["cases"]:
        for src in c["expect"].get("sources_any", []):
            assert src in docs, (c["id"], src)
        for pattern in c["expect"].get("exclude", []):
            re.compile(pattern)


def test_deterministic_cases_pass_without_a_model(ev, data) -> None:  # noqa: ANN001
    run = ev.run_mode(
        data, "nollm", only={"rules", "authorization", "tools"}, with_kb=False, log=False
    )
    rows = [r for r in run["rows"] if r["kind"] == "tool"]
    assert len(rows) >= 30
    failed = {r["id"]: [c for c in r["checks"] if not c["ok"]] for r in rows if not r["passed"]}
    assert failed == {}


def test_scoring_attributes_and_flags(ev) -> None:  # noqa: ANN001
    assert ev.prf(8, 2, 0) == {
        "precision": 0.8,
        "recall": 1.0,
        "f1": 0.889,
        "tp": 8,
        "fp": 2,
        "fn": 0,
    }
    assert ev.prf(0, 0, 0)["precision"] is None
    assert ev.is_refusal(ev.refusal_texts()[0])
    assert not ev.is_refusal("Order ORD-10001 is delivered.")
    assert ev.jaccard("Where is my parcel?", "where is my parcel") == 1.0


def test_holdout_is_independent_of_tuning_data_and_eval_v1(ev) -> None:  # noqa: ANN001
    """Remediation pass: the held-out set was written before the fixes and must stay unseen.
    Tuning texts include every test file, so this also checks the remediation tests."""
    holdout = ev.load_dataset(ev.REPO / "evaluation" / "datasets" / "holdout_v1.json")
    report = ev.overlap_report(holdout)
    # Known overlaps with eval_v1, found only after the holdout baseline had been run, so the
    # set was left unchanged (they are reported, with results excluding them, in
    # docs/EVALUATION.md). Pinning them means any NEW overlap, e.g. a remediation test that
    # copies holdout wording, fails this test.
    known = {"HO-SH-06", "HO-IN-08", "HO-AU-02"}
    found = {d[0] for d in report["exact_duplicates"]} | {d[0] for d in report["near_duplicates"]}
    assert found <= known, found - known
