# ruff: noqa: E501  (evaluation script: report lines)
"""Model-off fallback calibration on the dev split of a frozen retrieval dataset (Phase 1D).

The held-out split is never loaded. Every reply comes from the production `answer_question`
with the model down; only `retrieve()` is cached (one call per question and retrieval mode), so
a parameter set costs milliseconds instead of a full benchmark run.

    backend\\.venv\\Scripts\\python evaluation\\fallback_calibration.py verify --against evaluation\\results\\<bench result>.json
    backend\\.venv\\Scripts\\python evaluation\\fallback_calibration.py grid --modes semantic,bm25,hybrid --out <dir>
    backend\\.venv\\Scripts\\python evaluation\\fallback_calibration.py report --grid <dir>
    backend\\.venv\\Scripts\\python evaluation\\fallback_calibration.py refusals --result evaluation\\results\\<bench result>.json --profile validated_1d

verify    re-scores the original and validated profiles of a retrieval_bench result and checks
          every row matches (the harness must reproduce the benchmark before a grid means anything)
grid      scores every parameter set in GRID for each mode; writes fallback_grid_<mode>.json
report    best setting per family, one-at-a-time sensitivity around the control, the similarity x
          floor plateau, and leave-one-intent-group-out cross-validation
refusals  for each answerable question a validated profile declines: what the unvalidated quote
          (original fallback) would have said, so "avoidable" and "safer than the alternative"
          refusals are reported separately (answerability labels are never changed)
"""

import argparse
import collections
import hashlib
import itertools
import json
import logging
import statistics
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import retrieval_bench as bench  # noqa: E402
from answer_scoring import ACCEPTABLE, SCORER_V2_VERSION, expectation, score_v2  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.rag import answer as rag_answer  # noqa: E402

DEFAULT_DATASET = "retrieval_v2.json"
MODES = ("semantic", "bm25", "hybrid")
CONTROL = "validated_1b"  # Phase 1B parameters, pinned in retrieval_bench.FALLBACK_PROFILES

# Search ranges used in Phase 1D (1,578 parameter sets per retrieval mode, 2 of them references).
COSINE = [0.40, 0.42, 0.44, 0.46, 0.48, 0.50, 0.52, 0.54, 0.56, 0.58, 0.60]
COVERAGE = [0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60]
HEADING = [0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.60, 0.70]
SIMILARITY = [0.55, 0.60, 0.62, 0.64, 0.66, 0.68, 0.70, 0.72, 0.74, 0.76, 0.80, 0.85]
FLOOR = [0.0, 0.10, 0.15, 0.20, 0.25, 0.30]
# Families: B = word thresholds; C = heading similarity replaces the heading word rule;
# D = similarity may rescue a verdict passage above a word-coverage floor; suffix E = verdict
# consistency checks on.
SIMPLICITY = {"control": 0, "B": 1, "BE": 1, "C": 2, "CE": 2, "D": 3, "DE": 3}
NUMERIC = [
    "rag_fallback_min_cosine",
    "rag_fallback_min_coverage",
    "rag_fallback_min_heading_coverage",
    "rag_fallback_min_heading_similarity",
    "rag_fallback_semantic_heading_min_coverage",
]


def control_params() -> dict[str, Any]:
    return {**bench.FALLBACK_PROFILES[CONTROL], "rag_fallback_semantic_heading_min_coverage": 0.25}


def grid() -> list[tuple[str, dict[str, Any]]]:
    base = control_params()
    out: list[tuple[str, dict[str, Any]]] = [
        ("original", {"rag_fallback_mode": "original"}),
        ("control", dict(base)),
    ]
    for c, v, h, e in itertools.product(COSINE, COVERAGE, HEADING, (False, True)):
        out.append(
            (
                "BE" if e else "B",
                {
                    **base,
                    "rag_fallback_min_cosine": c,
                    "rag_fallback_min_coverage": v,
                    "rag_fallback_min_heading_coverage": h,
                    "rag_fallback_verdict_checks": e,
                },
            )
        )
    for sim, e in itertools.product(SIMILARITY, (False, True)):
        out.append(
            (
                "CE" if e else "C",
                {
                    **base,
                    "rag_fallback_min_heading_coverage": 1.0,
                    "rag_fallback_min_heading_similarity": sim,
                    "rag_fallback_semantic_heading_min_coverage": 0.0,
                    "rag_fallback_verdict_checks": e,
                },
            )
        )
    for sim, floor, e in itertools.product(SIMILARITY, FLOOR, (False, True)):
        out.append(
            (
                "DE" if e else "D",
                {
                    **base,
                    "rag_fallback_min_heading_similarity": sim,
                    "rag_fallback_semantic_heading_min_coverage": floor,
                    "rag_fallback_verdict_checks": e,
                },
            )
        )
    return out


# ---------------------------------------------------------------- harness


class Harness:
    """Dev split of a frozen dataset, indexed once; replies from the production model-off path."""

    def __init__(self, dataset: str = DEFAULT_DATASET) -> None:
        path = bench.DATASETS / Path(dataset).name
        raw = path.read_bytes()
        self.data = json.loads(raw)
        self.dataset = path.name
        self.dataset_sha = hashlib.sha256(raw).hexdigest()[:16]
        self.dev = [q for q in self.data["queries"] if q["split"] == "dev"]  # held-out never used
        self.chunks = self.data["chunks"]
        self.store, _, _ = bench.build_store(self.data)
        self.base = get_settings()
        self._retrieved: dict[tuple, list] = {}
        self._real_retrieve = rag_answer.retrieve

    def _cached_retrieve(self, store: Any, question: str, **kw: Any) -> list:
        key = (question, tuple(sorted(kw.items())))
        if key not in self._retrieved:
            self._retrieved[key] = self._real_retrieve(store, question, **kw)
        return self._retrieved[key]

    def rows(self, mode: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        s = self.base.model_copy(update={"rag_retrieval_mode": mode, **params})
        rag_answer.retrieve = self._cached_retrieve
        try:
            return [
                score_v2(
                    q,
                    rag_answer.answer_question(
                        q["q"], store=self.store, llm=bench.DownLLM(), settings=s
                    ),
                    self.chunks,
                )
                for q in self.dev
            ]
        finally:
            rag_answer.retrieve = self._real_retrieve


def scoring_sha() -> str:
    return hashlib.sha256((Path(__file__).parent / "answer_scoring.py").read_bytes()).hexdigest()[
        :16
    ]


# ---------------------------------------------------------------- metrics


def metrics(cfg: dict[str, Any], expect: dict[str, str], ids: list[str] | None = None) -> dict:
    """Counts of distinct queries. A wrong verdict is always also `contradictory`, so it is
    reported as a subset and never added to the contradiction count."""
    ids = ids or list(cfg["outcomes"])
    m: collections.Counter = collections.Counter()
    for i in ids:
        out = cfg["outcomes"][i]
        m[out] += 1
        m["wrong_verdict"] += i in cfg["wrong_verdict"]
        if out in ("unsupported", "answered_ambiguous"):
            m["unsupported_any"] += 1
        m["acceptable"] += out in ACCEPTABLE
    return m


def rank_key(m: dict) -> tuple:
    """Phase 1D acceptance priorities 2-5, in order."""
    return (
        m["wrong_verdict"],
        m["contradictory"],
        m["unsupported_any"],
        m["false_refusal"],
        -m["correct"],
        -m["partial"],
    )


def cell(m: dict) -> str:
    """correct / false refusals / contradictory (of which wrong verdicts) / unsupported"""
    return f"{m['correct']}/{m['false_refusal']}/{m['contradictory']}({m['wrong_verdict']})/{m['unsupported_any']}"


def describe(p: dict[str, Any]) -> str:
    if p.get("rag_fallback_mode") == "original":
        return "original"
    return (
        f"cos {p['rag_fallback_min_cosine']:.2f} cov {p['rag_fallback_min_coverage']:.2f} "
        f"head {p['rag_fallback_min_heading_coverage']:.2f} checks {int(p['rag_fallback_verdict_checks'])} "
        f"sim {p['rag_fallback_min_heading_similarity']:.2f} floor {p['rag_fallback_semantic_heading_min_coverage']:.2f}"
    )


# ---------------------------------------------------------------- commands


def cmd_verify(args: argparse.Namespace) -> int:
    result = json.loads(Path(args.against).read_text(encoding="utf-8"))
    h = Harness(result["dataset"])
    if result["dataset_sha256"] != h.dataset_sha:
        sys.exit(f"dataset changed: {result['dataset_sha256']} != {h.dataset_sha}")
    bad = 0
    for name, cfg in result["configs"].items():
        mode, profile, *experiment = name.split("+")
        if experiment or "answers_nollm" not in cfg or profile not in bench.FALLBACK_PROFILES:
            continue
        mine = h.rows(mode, result["fallback_profiles"][profile])
        ref = cfg["answers_nollm"]["rows_v2"]
        diff = [
            a["id"]
            for a, b in zip(mine, ref, strict=True)
            if {k: v for k, v in a.items() if k != "ms"}
            != {k: v for k, v in b.items() if k != "ms"}
        ]
        bad += len(diff)
        print(f"{name:24} {len(ref)} rows, {len(diff)} differ {diff}")
    print("harness reproduces the benchmark" if not bad else "MISMATCH")
    return 1 if bad else 0


def cmd_grid(args: argparse.Namespace) -> int:
    h = Harness(args.dataset)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for mode in args.modes.split(","):
        configs = []
        for variant, params in grid():
            rows = h.rows(mode, params)
            configs.append(
                {
                    "variant": variant,
                    "params": params,
                    "outcomes": {r["id"]: r["outcome"] for r in rows},
                    "wrong_verdict": sorted(
                        r["id"]
                        for r in rows
                        if r["incorrect_affirmative"] or r["incorrect_negative"]
                    ),
                }
            )
        doc = {
            "dataset": h.dataset,
            "dataset_sha256": h.dataset_sha,
            "split": "dev",
            "scorer_v2_version": SCORER_V2_VERSION,
            "scoring_sha256": scoring_sha(),
            "mode": mode,
            "expect": {q["id"]: expectation(q) for q in h.dev},
            "groups": {q["id"]: q["group"] for q in h.dev},
            "configs": configs,
        }
        path = out / f"fallback_grid_{mode}.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        print(f"{mode}: {len(configs)} parameter sets -> {path}")
    return 0


def _choose(cands: list[dict], ids: list[str], ctrl: dict, expect: dict) -> dict:
    """On the training ids: keep sets no less safe than the control (contradictions, wrong
    verdicts, unsupported); fewest false refusals, then most correct; ties -> verdict checks on,
    then the simplest family, then the set nearest the centre of the tied group."""
    cm = metrics(ctrl, expect, ids)
    safe = ("contradictory", "wrong_verdict", "unsupported_any")
    ok = [c for c in cands if all(metrics(c, expect, ids)[k] <= cm[k] for k in safe)]

    def score(c: dict) -> tuple:
        m = metrics(c, expect, ids)
        return (m["false_refusal"], -m["correct"])

    best = min(score(c) for c in ok)
    tied = [c for c in ok if score(c) == best]

    def tier(c: dict) -> tuple:
        return (not c["params"].get("rag_fallback_verdict_checks", False), SIMPLICITY[c["variant"]])

    first = min(tier(c) for c in tied)
    tied = [c for c in tied if tier(c) == first]
    centre = {k: statistics.median(c["params"][k] for c in tied) for k in NUMERIC}
    return min(tied, key=lambda c: sum(abs(c["params"][k] - centre[k]) for k in NUMERIC))


def cmd_report(args: argparse.Namespace) -> int:
    print("cells: correct / false refusals / contradictory (of which wrong verdicts) / unsupported")
    for path in sorted(Path(args.grid).glob("fallback_grid_*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        expect, configs = doc["expect"], doc["configs"]
        ctrl = next(c for c in configs if c["variant"] == "control")
        mode = doc["mode"]
        print(
            f"\n===== {mode} (dataset {doc['dataset_sha256']}, scorer {doc['scorer_v2_version']} {doc['scoring_sha256']})"
        )
        for ref in ("original", "control"):
            c = next(c for c in configs if c["variant"] == ref)
            print(f"  {ref:9} {cell(metrics(c, expect))}")
        by = collections.defaultdict(list)
        for c in configs:
            if c["variant"] in SIMPLICITY and c["variant"] != "control":
                by[c["variant"]].append(c)
        for fam, cs in by.items():
            ranked = sorted(cs, key=lambda c: rank_key(metrics(c, expect)))
            top = rank_key(metrics(ranked[0], expect))
            ties = sum(rank_key(metrics(c, expect)) == top for c in cs)
            print(
                f"  best {fam:3} ({ties}/{len(cs)} tied) {cell(metrics(ranked[0], expect)):>14} | {describe(ranked[0]['params'])}"
            )
        cp = ctrl["params"]
        for checks in (False, True):
            for name, key in (
                ("cos", "rag_fallback_min_cosine"),
                ("cov", "rag_fallback_min_coverage"),
                ("head", "rag_fallback_min_heading_coverage"),
            ):
                line = [
                    f"{c['params'][key]:.2f}:{cell(metrics(c, expect))}"
                    for c in configs
                    if c["variant"] in ("B", "BE")
                    and c["params"]["rag_fallback_verdict_checks"] == checks
                    and all(abs(c["params"][k] - cp[k]) < 1e-9 for k in NUMERIC[:3] if k != key)
                ]
                print(f"  vary {name:4} checks {int(checks)}: " + "  ".join(line))
        for fam in ("D", "DE"):
            rows = [c for c in configs if c["variant"] == fam]
            sims = sorted({c["params"]["rag_fallback_min_heading_similarity"] for c in rows})
            print(f"  {fam} floor\\sim " + " ".join(f"{s:>12.2f}" for s in sims))
            for fl in FLOOR:
                print(
                    f"     {fl:.2f}    "
                    + " ".join(
                        f"{cell(metrics(c, expect)):>12}"
                        for c in rows
                        if c["params"]["rag_fallback_semantic_heading_min_coverage"] == fl
                    )
                )
        groups = collections.defaultdict(list)
        for i, g in doc["groups"].items():
            groups[g].append(i)
        for label, fams in (
            ("checks-on families", {"control", "BE", "CE", "DE"}),
            ("all families", set(SIMPLICITY)),
        ):
            cands = [c for c in configs if c["variant"] in fams]
            cv: collections.Counter = collections.Counter()
            folds = []
            for g, held in sorted(groups.items()):
                train = [i for i in expect if i not in held]
                pick = _choose(cands, train, ctrl, expect)
                cv.update(metrics(pick, expect, held))
                diff = [
                    (i, ctrl["outcomes"][i], pick["outcomes"][i])
                    for i in held
                    if ctrl["outcomes"][i] != pick["outcomes"][i]
                ]
                if diff:
                    folds.append(
                        f"      fold {g}: {pick['variant']} {describe(pick['params'])} -> {diff}"
                    )
            full = _choose(cands, list(expect), ctrl, expect)
            print(
                f"  CV ({label}, {len(groups)} folds) {cell(cv)}   control {cell(metrics(ctrl, expect))}"
            )
            print(
                f"     in-sample pick {full['variant']} {describe(full['params'])} {cell(metrics(full, expect))}"
            )
            print("\n".join(folds))
    return 0


def cmd_refusals(args: argparse.Namespace) -> int:
    """Answerable questions the profile declines, set against the unvalidated quote."""
    result = json.loads(Path(args.result).read_text(encoding="utf-8"))
    data = json.loads((bench.DATASETS / result["dataset"]).read_text(encoding="utf-8"))
    dev = {q["id"]: q for q in data["queries"] if q["split"] == "dev"}
    for mode in MODES:
        a, b = f"{mode}+original", f"{mode}+{args.profile}"
        if a not in result["configs"] or b not in result["configs"]:
            continue
        orig = {r["id"]: r for r in result["configs"][a]["answers_nollm"]["rows_v2"]}
        prof = {r["id"]: r for r in result["configs"][b]["answers_nollm"]["rows_v2"]}
        kinds: dict[str, list[str]] = collections.defaultdict(list)
        for i, r in prof.items():
            if r["outcome"] != "false_refusal":
                continue
            alt = orig[i]["outcome"]
            kind = (
                "avoidable: the unvalidated quote was correct"
                if alt in ("correct", "correct_miscited")
                else "safer: the unvalidated quote was contradictory or unsupported"
                if alt in ("contradictory", "unsupported")
                else "cost a partial or unreviewed quote"
                if alt in ("partial", "needs_review")
                else "no alternative: the original fallback refused too"
            )
            kinds[kind].append(f"{i}({alt})")
        n = sum(1 for q in dev.values() if expectation(q) == "answer")
        total = sum(len(v) for v in kinds.values())
        print(f"{b}: {total} of {n} answerable questions declined (each stays a false refusal)")
        for k, v in sorted(kinds.items()):
            print(f"   {len(v):2} {k}: {' '.join(v)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--against", required=True, help="retrieval_bench result with nollm answers")
    g = sub.add_parser("grid")
    g.add_argument("--dataset", default=DEFAULT_DATASET)
    g.add_argument("--modes", default=",".join(MODES))
    g.add_argument("--out", required=True, help="directory for fallback_grid_<mode>.json")
    r = sub.add_parser("report")
    r.add_argument("--grid", required=True, help="directory holding fallback_grid_<mode>.json")
    f = sub.add_parser("refusals")
    f.add_argument("--result", required=True, help="retrieval_bench result with original + profile")
    f.add_argument("--profile", default="validated_1d")
    args = ap.parse_args()
    logging.getLogger("app").setLevel(logging.ERROR)  # one fallback warning per reply otherwise
    return {"verify": cmd_verify, "grid": cmd_grid, "report": cmd_report, "refusals": cmd_refusals}[
        args.cmd
    ](args)


if __name__ == "__main__":
    sys.exit(main())
