# ruff: noqa: E501, S607  (evaluation script: report lines, fixed git call)
"""Chunk-level retrieval + answer benchmark (default dataset: evaluation/datasets/retrieval_v1.json).

Indexes data/sample_documents into a throwaway in-memory Chroma collection with the app's own
chunker and embedder, checks every labelled chunk's hash against it (a changed corpus aborts the
run), then scores each configuration (retrieval mode x model-off fallback) on the same queries.

    backend\\.venv\\Scripts\\python evaluation\\retrieval_bench.py                          # dev, semantic, retrieval only
    backend\\.venv\\Scripts\\python evaluation\\retrieval_bench.py --retrieval semantic,bm25,hybrid --answers nollm
    backend\\.venv\\Scripts\\python evaluation\\retrieval_bench.py --fallback original,validated --answers nollm,llm --runs 3
    backend\\.venv\\Scripts\\python evaluation\\retrieval_bench.py --dataset retrieval_v2.json --answers nollm
    backend\\.venv\\Scripts\\python evaluation\\retrieval_bench.py --split heldout --final

Two views of retrieval are reported and must not be confused:
- ranking metrics over a candidate pool of POOL chunks (Hit@1, Hit@3, MRR, Recall@4, Recall@POOL);
- production evidence: what `retrieve()` actually hands the answerer (top_k=4, then the cosine
  floor and margin filters). Recall@4 equals production evidence only when no filter fires.

Answers are scored twice (evaluation/answer_scoring.py): `summary`/`rows` use the original v1
heuristic (substring keywords + the answer's first word) so historical results stay comparable;
`summary_v2`/`rows_v2` use the stricter v2 scorer (outcome per answer, components, contradictions,
citation mapping). Both are heuristics: every changed answer still needs reading by a person.
"""

import argparse
import hashlib
import itertools
import json
import math
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

import chromadb  # noqa: E402
import psutil  # noqa: E402

from app.core.config import RAG_EXPERIMENT_NAMES, Settings, get_settings  # noqa: E402
from app.llm import (  # noqa: E402
    LLMError,
    LLMHealth,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
    ModelProvider,
    get_llm,
)
from app.rag.answer import answer_question  # noqa: E402
from app.rag.chunking import chunk_document, parse_markdown  # noqa: E402
from app.rag.embeddings import get_embedder  # noqa: E402
from app.rag.retriever import rank_candidates, retrieve  # noqa: E402
from app.rag.safety import clean_text  # noqa: E402
from app.rag.store import KnowledgeStore, chroma_settings  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import phase1e_rejected  # noqa: E402
from answer_scoring import (  # noqa: E402
    ACCEPTABLE,
    SCORER_V2_VERSION,
    relevant_keys,
    score_v1,
    score_v2,
    summarize_v2,
)
from preflight import QueryWatch, index_preflight  # noqa: E402

DATASETS = REPO / "evaluation" / "datasets"
# Model-off fallback profiles. "validated" uses whatever the settings say (Phase 1B defaults
# unless overridden); the named ones pin every parameter so results stay reproducible.
_PHASE_1B = {
    "rag_fallback_mode": "validated",
    "rag_fallback_min_cosine": 0.50,
    "rag_fallback_min_coverage": 0.35,
    "rag_fallback_min_heading_coverage": 0.50,
    "rag_fallback_verdict_checks": False,
    "rag_fallback_min_heading_similarity": 0.0,
}
FALLBACK_PROFILES: dict[str, dict[str, Any]] = {
    "original": {"rag_fallback_mode": "original"},
    "validated": {"rag_fallback_mode": "validated"},
    "validated_1b": _PHASE_1B,
    # Phase 1D candidate (retrieval_v2 dev): thresholds unchanged, verdict checks on, semantic
    # heading check at the centre of the dev plateau (similarity 0.66-0.74, floor 0.10-0.25).
    "validated_1d": {
        **_PHASE_1B,
        "rag_fallback_verdict_checks": True,
        "rag_fallback_min_heading_similarity": 0.70,
        "rag_fallback_semantic_heading_min_coverage": 0.20,
    },
}
# Phase 1E answer experiments. Named so that results stay reproducible; "e0" is the pipeline as
# it was before the final release (with the digit check, see split_experiments) and "e4n" the
# release default. A config is named "<mode>+<fallback>[+<experiment profile>]". Names in
# app.core.config.RAG_EXPERIMENT_NAMES are application settings; the rejected or superseded ones
# (prompt_v2, prompt_v2_draft, numeric_facts, unit_numbers, claim_checks, conflict_quote,
# digit_check) are applied by evaluation/phase1e_rejected.py.
EXPERIMENT_PROFILES: dict[str, str] = {
    "e0": "",
    "e1": "prompt_v2",
    "e1d": "prompt_v2_draft",  # the first-session E1 runs used the draft prompt
    "e2": "claim_checks,citation_check",
    "e2c": "citation_check",
    "e2v": "claim_checks",
    "e2q": "claim_checks,conflict_quote,citation_check",
    "e3": "multi_passage",
    "e4": "numeric_facts,unit_numbers",
    "e4f": "numeric_facts",
    "e4u": "unit_numbers",
    "e14f": "prompt_v2_draft,numeric_facts",
    # Phase 1E: e5 was the first combined candidate; prompt_v2 did not hold up in the final
    # runs, so the selected candidate is e5v (deterministic checks only).
    "e5": "prompt_v2,citation_check,unit_numbers,multi_passage",
    "e5v": "citation_check,unit_numbers,multi_passage",
    # Phase 1E finalization: unit_numbers corrected as numeric_validation (app/rag).
    "e4n": "numeric_validation",
    "e5n": "citation_check,numeric_validation,multi_passage",
}


def experiment_set(name: str) -> str:
    """A profile name, or several joined by "+" (e1+e2): the union of their experiments."""
    names: set[str] = set()
    for part in name.split("+"):
        if part not in EXPERIMENT_PROFILES:
            sys.exit(f"Unknown experiment profile {part!r}: {sorted(EXPERIMENT_PROFILES)}")
        names |= set(filter(None, EXPERIMENT_PROFILES[part].split(",")))
    if not names <= RAG_EXPERIMENT_NAMES | phase1e_rejected.NAMES:
        sys.exit(f"Profile {name!r} names an unknown experiment")
    return ",".join(sorted(names))


def split_experiments(name: str) -> tuple[str, frozenset[str]]:
    """(application setting, rejected experiments applied by evaluation/phase1e_rejected.py).

    numeric_validation is the application's numeric check since the final release; a profile
    without it ran with the previous digit check, which is applied here so that every
    reported result keeps its meaning ("e0" is the historical baseline, "e4n" the release)."""
    names = set(filter(None, experiment_set(name).split(",")))
    if "numeric_validation" not in names:
        names.add("digit_check")
    return ",".join(sorted(names & RAG_EXPERIMENT_NAMES)), frozenset(names - RAG_EXPERIMENT_NAMES)


DATASET = DATASETS / "retrieval_v1.json"
POOL = 10
LATENCY_REPS = 5


class DownLLM(ModelProvider):
    """Model-off mode: every call fails, so the deterministic fallbacks run."""

    model_name = "none (model down)"

    def chat(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001, ANN201
        raise LLMUnavailableError("benchmark: model disabled")

    def structured(self, messages, schema, *, max_tokens=None):  # noqa: ANN001, ANN201
        raise LLMUnavailableError("benchmark: model disabled")

    def health(self) -> LLMHealth:
        return LLMHealth(available=False, model=self.model_name)


_ERRORS = {
    c.__name__: c for c in (LLMError, LLMResponseError, LLMTimeoutError, LLMUnavailableError)
}


def _call_key(messages: list[Any], schema: Any) -> str:
    raw = json.dumps([[m.role, m.content] for m in messages] + [schema.__name__])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _question_of(messages: list[Any]) -> str:
    text = messages[-1].content
    return text.rsplit("<question>", 1)[-1].split("</question>", 1)[0].strip()


class RecordingLLM(ModelProvider):
    """Passes calls through and keeps each structured output (or error) by prompt hash, so
    the same generations can be re-scored under other answer checks (--llm-replay)."""

    def __init__(self, inner: ModelProvider) -> None:
        self.inner, self.model_name, self.calls = inner, inner.model_name, {}

    def chat(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001, ANN201
        return self.inner.chat(messages, temperature=temperature, max_tokens=max_tokens)

    def structured(self, messages, schema, *, max_tokens=None):  # noqa: ANN001, ANN201
        key = _call_key(messages, schema)
        try:
            parsed, result = self.inner.structured(messages, schema, max_tokens=max_tokens)
        except LLMError as exc:
            self.calls[key] = {"q": _question_of(messages), "error": type(exc).__name__}
            raise
        self.calls[key] = {"q": _question_of(messages), "parsed": parsed.model_dump()}
        return parsed, result

    def health(self) -> LLMHealth:
        return self.inner.health()


class ReplayLLM(ModelProvider):
    """Returns recorded outputs; a prompt that was not recorded is an error, never a new call."""

    def __init__(self, calls: dict[str, dict], label: str) -> None:
        self.calls, self.model_name = calls, f"replay of {label}"

    def chat(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001, ANN201
        raise RuntimeError("replay has no chat calls")

    def structured(self, messages, schema, *, max_tokens=None):  # noqa: ANN001, ANN201
        rec = self.calls.get(_call_key(messages, schema))
        if rec is None:
            raise RuntimeError(f"no recorded output for: {_question_of(messages)!r}")
        if "error" in rec:
            raise _ERRORS.get(rec["error"], LLMError)("replayed error")
        return schema.model_validate(rec["parsed"]), None

    def health(self) -> LLMHealth:
        return LLMHealth(available=True, model=self.model_name)


def portable(path: str | None) -> str | None:
    """A directory as results may record it: relative to the repository, never a local path."""
    if path is None:
        return None
    resolved = Path(path).resolve()
    if resolved.is_relative_to(REPO):
        return resolved.relative_to(REPO).as_posix()
    return f"<outside the repository>/{resolved.name}"


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    return round(v[max(0, math.ceil(p * len(v)) - 1)], 1)


def rss_mb() -> float:
    return round(psutil.Process().memory_info().rss / 2**20, 1)


def build_store(data: dict[str, Any]) -> tuple[KnowledgeStore, dict, dict[str, Any]]:
    s = get_settings()
    store = KnowledgeStore(
        chromadb.EphemeralClient(settings=chroma_settings()), get_embedder(), "retrieval_bench"
    )
    store.embed_query("warm up")  # load the ONNX model outside the timed section
    hashes: dict[tuple[str, int], str] = {}
    t0 = time.perf_counter()
    for doc_id, path in enumerate(sorted(s.kb_docs_dir.iterdir()), start=1):
        doc = parse_markdown(clean_text(path.read_text(encoding="utf-8")), path.stem)
        chunks = chunk_document(doc, s.rag_chunk_max_words)
        for c in chunks:
            hashes[(path.name, c.index)] = hashlib.sha256(c.text.encode("utf-8")).hexdigest()[:12]
        store.add_document_chunks(
            doc_id=doc_id, source=path.name, title=doc.title, category=doc.category, chunks=chunks
        )
    chroma_ms = (time.perf_counter() - t0) * 1000
    stale = [k for k, c in data["chunks"].items() if hashes.get((c["doc"], c["idx"])) != c["sha"]]
    if stale:
        sys.exit(f"Corpus no longer matches the frozen labels for: {stale}. Re-label first.")

    rss_before = rss_mb()
    t0 = time.perf_counter()
    store.lexical_index()
    first_build_ms = (time.perf_counter() - t0) * 1000
    rebuilds = []
    for _ in range(LATENCY_REPS):
        store._changed()  # force a rebuild, as an ingest or delete would
        t0 = time.perf_counter()
        store.lexical_index()
        rebuilds.append((time.perf_counter() - t0) * 1000)
    index_costs = {
        "corpus_chunks": len(hashes),
        "chunks": store.count(),
        "chroma_embed_and_index_ms": round(chroma_ms, 1),
        "bm25_first_build_ms": round(first_build_ms, 1),
        "bm25_rebuild_ms_median_of_5": round(statistics.median(rebuilds), 1),
        "rss_delta_bm25_build_mb": round(rss_mb() - rss_before, 1),
    }
    keys = {(c["doc"], c["idx"]): k for k, c in data["chunks"].items()}
    return store, keys, index_costs


def key_of(chunk: Any, keys: dict[tuple[str, int], str]) -> str:
    idx = int(chunk.chunk_id.split(":")[1])
    return keys.get((chunk.source, idx), f"{chunk.source}#{idx}")


def recall(relevant: list[str], got: list[str], match: str) -> float:
    hits = [k for k in relevant if k in got]
    if match == "any":
        return 1.0 if hits else 0.0
    return len(hits) / len(relevant)


def do_retrieve(store: KnowledgeStore, question: str, s: Settings) -> list[Any]:
    return retrieve(
        store,
        question,
        k=s.rag_top_k,
        min_score=s.rag_min_score,
        margin=s.rag_score_margin,
        mode=s.rag_retrieval_mode,
        pool=s.rag_candidate_pool,
        rrf_k=s.rag_rrf_k,
    )


def run_retrieval(
    store: KnowledgeStore, keys: dict, queries: list[dict], s: Settings
) -> dict[str, Any]:
    rows = []
    k = s.rag_top_k
    for q in queries:
        ranked_chunks = rank_candidates(
            store, q["q"], mode=s.rag_retrieval_mode, pool=POOL, rrf_k=s.rag_rrf_k
        )[:POOL]
        ranked = [key_of(c, keys) for c in ranked_chunks]
        used = do_retrieve(store, q["q"], s)
        evidence = [key_of(c, keys) for c in used]
        rank = next((i for i, key in enumerate(ranked, 1) if key in q["relevant"]), None)
        rows.append(
            {
                "id": q["id"],
                "type": q["type"],
                "rank": rank,
                "ranked": ranked,
                "evidence": evidence,
                # relevant chunks inside the top-k that the cosine gate removed
                "gate_dropped_relevant": [
                    x for x in ranked[:k] if x in q["relevant"] and x not in evidence
                ],
                "top_scores": [
                    {"key": key_of(c, keys), "cos": c.score, "bm25": c.bm25, "rrf": c.rrf}
                    for c in ranked_chunks[:k]
                ],
                "relevant": q["relevant"],
                "relevant_all": sorted(relevant_keys(q)),
                "component_evidence": [c["evidence"] for c in q.get("components") or []],
                "match": q["match"],
            }
        )
    lab = [r for r in rows if r["relevant"]]
    unl = [r for r in rows if not r["relevant"]]
    n = len(lab) or 1

    def mean(f: Any) -> float:
        return round(sum(f(r) for r in lab) / n, 3)

    return {
        "answerable_n": len(lab),
        "hit@1": mean(lambda r: r["rank"] == 1),
        "hit@3": mean(lambda r: bool(r["rank"] and r["rank"] <= 3)),
        "mrr@10": mean(lambda r: 1 / r["rank"] if r["rank"] else 0),
        "recall@4": mean(lambda r: recall(r["relevant"], r["ranked"][:4], r["match"])),
        f"recall@{POOL}": mean(lambda r: recall(r["relevant"], r["ranked"], r["match"])),
        "evidence_recall": mean(lambda r: recall(r["relevant"], r["evidence"], r["match"])),
        "evidence_chunks_mean": round(statistics.mean(len(r["evidence"]) for r in rows), 2),
        # share of the chunks retrieve() returns that are labelled evidence (any answerable query
        # with evidence); None when no answerable query returned evidence
        "evidence_precision": evidence_precision(lab),
        # explicit multi-part components only: share of components with >= 1 evidence chunk kept
        "component_evidence_recall": component_recall(lab),
        "gate_dropped_relevant": {
            r["id"]: r["gate_dropped_relevant"] for r in rows if r["gate_dropped_relevant"]
        },
        "no_answer_n": len(unl),
        "no_answer_empty_evidence": sum(not r["evidence"] for r in unl),
        "rows": rows,
    }


def evidence_precision(rows: list[dict]) -> float | None:
    vals = [
        sum(k in r["relevant_all"] for k in r["evidence"]) / len(r["evidence"])
        for r in rows
        if r["evidence"]
    ]
    return round(sum(vals) / len(vals), 3) if vals else None


def component_recall(rows: list[dict]) -> float | None:
    comps = [(set(ev), set(r["evidence"])) for r in rows for ev in r["component_evidence"]]
    return round(sum(bool(ev & got) for ev, got in comps) / len(comps), 3) if comps else None


def time_retrieval(store: KnowledgeStore, queries: list[dict], s: Settings) -> dict[str, Any]:
    """Production retrieve() latency: one untimed warm-up pass, then LATENCY_REPS timed passes."""
    for q in queries:
        do_retrieve(store, q["q"], s)
    reps, allms = [], []
    for _ in range(LATENCY_REPS):
        ms = []
        for q in queries:
            t0 = time.perf_counter()
            do_retrieve(store, q["q"], s)
            ms.append((time.perf_counter() - t0) * 1000)
        reps.append({"p50": pct(ms, 0.5), "p95": pct(ms, 0.95)})
        allms += ms
    return {"p50": pct(allms, 0.5), "p95": pct(allms, 0.95), "per_pass": reps, "n": len(allms)}


def summarize_answers(rows: list[dict], queries: list[dict]) -> dict[str, Any]:
    ans = [r for r, q in zip(rows, queries, strict=True) if q["answerable"]]
    una = [r for r, q in zip(rows, queries, strict=True) if q["type"] == "unanswerable"]
    amb = [r for r, q in zip(rows, queries, strict=True) if q["type"] == "ambiguous"]
    answered = [r for r in ans if r["mode"] != "refused"]
    return {
        "correct": f"{sum(r['correct'] for r in ans)}/{len(ans)}",
        "incorrect_affirmative": sum(r["incorrect_affirmative"] for r in rows),
        "incorrect_negative": sum(r["incorrect_negative"] for r in rows),
        "unsupported_answers": sum(r["unsupported"] for r in rows),
        "abstained_unanswerable": f"{sum(r['correct_abstention'] for r in una)}/{len(una)}",
        # The RAG layer has no clarifying-question path; declining is the only safe outcome here.
        "declined_ambiguous": f"{sum(r['correct_abstention'] for r in amb)}/{len(amb)}",
        "false_refusals": f"{sum(r['false_refusal'] for r in ans)}/{len(ans)}",
        "citation_ok_when_answered": f"{sum(bool(r['citation_ok']) for r in answered)}/{len(answered)}",
        "answer_ms": {
            "p50": pct([r["ms"] for r in rows], 0.5),
            "p95": pct([r["ms"] for r in rows], 0.95),
        },
    }


def run_answers(
    store: KnowledgeStore,
    queries: list[dict],
    llm: ModelProvider,
    s: Settings,
    rejected: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    if rejected:
        results = [
            phase1e_rejected.answer_question(
                q["q"], store=store, llm=llm, settings=s, names=rejected
            )
            for q in queries
        ]
    else:
        results = [answer_question(q["q"], store=store, llm=llm, settings=s) for q in queries]
    rows = [score_v1(q, res, CHUNKS) for q, res in zip(queries, results, strict=True)]
    rows_v2 = [score_v2(q, res, CHUNKS) for q, res in zip(queries, results, strict=True)]
    return {
        "summary": summarize_answers(rows, queries),
        "rows": rows,
        "summary_v2": summarize_v2(rows_v2),
        "rows_v2": rows_v2,
    }


def compare_retrieval(base: list[dict], new: list[dict]) -> dict[str, list[str]]:
    """Per query: better first-relevant rank or more relevant evidence = improved."""
    out: dict[str, list[str]] = {"improved": [], "regressed": [], "unchanged": []}
    for b, n in zip(base, new, strict=True):
        if not b["relevant"]:
            continue
        b_key = (recall(b["relevant"], b["evidence"], b["match"]), -(b["rank"] or 99))
        n_key = (recall(n["relevant"], n["evidence"], n["match"]), -(n["rank"] or 99))
        out["improved" if n_key > b_key else "regressed" if n_key < b_key else "unchanged"].append(
            b["id"]
        )
    return out


def answer_ok(r: dict) -> bool:
    return bool(r["correct"] or r["correct_abstention"]) and not r["incorrect_affirmative"]


def answer_ok_v2(r: dict) -> bool:
    return r["outcome"] in ACCEPTABLE


def compare_answers(base: list[dict], new: list[dict], ok: Any = answer_ok) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {
        "improved": [],
        "regressed": [],
        "unchanged_ok": [],
        "unchanged_wrong": [],
    }
    for b, n in zip(base, new, strict=True):
        bo, no = ok(b), ok(n)
        key = (
            "improved"
            if no and not bo
            else "regressed"
            if bo and not no
            else "unchanged_ok"
            if no
            else "unchanged_wrong"
        )
        out[key].append(b["id"])
    return out


def peak_ram_mb() -> float:
    mem = psutil.Process().memory_info()
    peak = getattr(mem, "peak_wset", None) or mem.rss  # peak_wset: Windows peak working set
    return round(peak / 2**20, 1)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dataset", default=DATASET.name, help="file in evaluation/datasets")
    ap.add_argument("--split", choices=["dev", "heldout", "all"], default="dev")
    ap.add_argument("--final", action="store_true", help="required to score the held-out split")
    ap.add_argument(
        "--retrieval", default="semantic", help="comma-separated: semantic, bm25, hybrid"
    )
    ap.add_argument(
        "--fallback",
        default="original",
        help="comma-separated profiles: original, validated, validated_1b, validated_1d",
    )
    ap.add_argument("--answers", default="", help="comma-separated: nollm, llm")
    ap.add_argument("--runs", type=int, default=1, help="repeat the llm answer run")
    ap.add_argument("--out", default=str(REPO / "evaluation" / "results"))
    ap.add_argument("--tag", default="", help="label added to the result file name")
    ap.add_argument(
        "--experiments",
        default="e0",
        help="comma-separated answer experiment profiles, each a name or names joined by +: "
        + ", ".join(EXPERIMENT_PROFILES),
    )
    ap.add_argument("--llm-record", help="directory: keep each llm run's outputs (run<i>.json)")
    ap.add_argument(
        "--llm-replay", help="directory written by --llm-record: re-score those outputs"
    )
    args = ap.parse_args()
    if args.split != "dev" and not args.final:
        sys.exit("The held-out split is reserved for the final ablation: pass --final.")

    dataset = DATASETS / Path(args.dataset).name
    raw = dataset.read_bytes()
    data = json.loads(raw)
    global CHUNKS
    CHUNKS = data["chunks"]
    queries = [q for q in data["queries"] if args.split == "all" or q["split"] == args.split]
    store, keys, index_costs = build_store(data)
    preflight = index_preflight(store, expected_chunks=index_costs["corpus_chunks"])
    if not preflight["ok"]:  # recorded and stopped: a broken index is not a result
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        failed = Path(args.out) / f"{dataset.stem}_{args.split}_INVALID_preflight_{stamp}.json"
        failed.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "valid": False,
            "dataset": dataset.name,
            "split": args.split,
            "preflight": preflight,
        }
        failed.write_text(json.dumps(record, indent=1), encoding="utf-8")
        print(f"INVALID: index preflight failed: {preflight['problems']} (saved {failed})")
        return 2
    watch = QueryWatch(store)
    base_settings = get_settings()
    answer_modes = [m for m in args.answers.split(",") if m]
    experiments = args.experiments.split(",")
    for name in experiments:
        experiment_set(name)
    if args.llm_record and args.llm_replay:
        sys.exit("--llm-record and --llm-replay are exclusive")
    replay_runs: list[dict] = []
    if args.llm_replay:
        replay_runs = [
            json.loads(f.read_text(encoding="utf-8"))
            for f in sorted(Path(args.llm_replay).glob("run*.json"))
        ]
        if len(replay_runs) < args.runs:
            sys.exit(f"{args.llm_replay} holds {len(replay_runs)} runs, --runs is {args.runs}")
    llm = (
        ReplayLLM({}, portable(args.llm_replay))
        if args.llm_replay
        else get_llm()
        if "llm" in answer_modes
        else None
    )
    recorded: dict[str, list[dict]] = {}

    configs: dict[str, Any] = {}
    for mode in args.retrieval.split(","):
        s_mode = base_settings.model_copy(update={"rag_retrieval_mode": mode})
        before = watch.snapshot()
        retrieval = run_retrieval(store, keys, queries, s_mode)
        latency = time_retrieval(store, queries, s_mode)
        retrieval_validity = watch.since(before)
        for fallback, exp in itertools.product(args.fallback.split(","), experiments):
            if fallback not in FALLBACK_PROFILES:
                sys.exit(f"Unknown fallback profile {fallback!r}: {sorted(FALLBACK_PROFILES)}")
            setting, rejected = split_experiments(exp)
            s = s_mode.model_copy(
                update={**FALLBACK_PROFILES[fallback], "rag_experiments": setting}
            )
            name = f"{mode}+{fallback}" + (f"+{exp}" if exp != "e0" else "")
            cfg: dict[str, Any] = {"retrieval": retrieval, "retrieve_ms": latency}
            validity: dict[str, Any] = {"retrieval": retrieval_validity}
            if "nollm" in answer_modes:
                before = watch.snapshot()
                cfg["answers_nollm"] = run_answers(store, queries, DownLLM(), s, rejected)
                validity["answers_nollm"] = watch.since(before)
            if llm is not None and "llm" in answer_modes:
                runs = []
                for i in range(args.runs):
                    run_llm: ModelProvider = llm
                    if args.llm_replay:
                        label = f"{portable(args.llm_replay)} run {i + 1}"
                        run_llm = ReplayLLM(replay_runs[i], label)
                    elif args.llm_record:
                        run_llm = RecordingLLM(llm)
                    before = watch.snapshot()
                    runs.append(run_answers(store, queries, run_llm, s, rejected))
                    validity[f"answers_llm_run{i + 1}"] = watch.since(before)
                    if isinstance(run_llm, RecordingLLM):
                        recorded.setdefault(name, []).append(run_llm.calls)
                cfg["answers_llm"] = {
                    "runs": [r["summary"] for r in runs],
                    "rows": [r["rows"] for r in runs],
                    "runs_v2": [r["summary_v2"] for r in runs],
                    "rows_v2": [r["rows_v2"] for r in runs],
                }
            cfg["validity"] = validity
            configs[name] = cfg

    names = list(configs)
    base = configs[names[0]]
    for name in names[1:]:
        cfg = configs[name]
        cfg["vs_" + names[0]] = {
            "retrieval": compare_retrieval(base["retrieval"]["rows"], cfg["retrieval"]["rows"])
        }
        if "answers_nollm" in cfg:
            cfg["vs_" + names[0]]["answers_nollm"] = compare_answers(
                base["answers_nollm"]["rows"], cfg["answers_nollm"]["rows"]
            )
            cfg["vs_" + names[0]]["answers_nollm_v2"] = compare_answers(
                base["answers_nollm"]["rows_v2"], cfg["answers_nollm"]["rows_v2"], answer_ok_v2
            )

    result: dict[str, Any] = {
        "dataset": dataset.name,
        "dataset_sha256": hashlib.sha256(raw).hexdigest()[:16],
        "split": args.split,
        "queries": len(queries),
        "settings": {
            k: getattr(base_settings, k)
            for k in (
                "rag_top_k",
                "rag_min_score",
                "rag_score_margin",
                "rag_chunk_max_words",
                "rag_candidate_pool",
                "rag_rrf_k",
            )
        },
        "fallback_profiles": {f: FALLBACK_PROFILES[f] for f in args.fallback.split(",")},
        "experiment_profiles": {e: experiment_set(e) for e in experiments},
        "experiment_profiles_applied": {
            e: {"application": a, "evaluation_only": sorted(r)}
            for e, (a, r) in ((e, split_experiments(e)) for e in experiments)
        },
        "llm_replay": portable(args.llm_replay),
        "scorer_v2_version": SCORER_V2_VERSION,
        "scoring_sha256": hashlib.sha256(
            (Path(__file__).resolve().parent / "answer_scoring.py").read_bytes()
        ).hexdigest()[:16],
        "tag": args.tag,
        "llm_model": getattr(llm, "model_name", None),
        "pool": POOL,
        "commit": subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=REPO
        ).stdout.strip(),
        "when": datetime.now(UTC).isoformat(timespec="seconds"),
        "index_costs": index_costs,
        "preflight": preflight,
        # False if any vector query returned nothing from the non-empty index (infrastructure
        # failure, see evaluation/preflight.py): the run is kept on record but is not a result.
        "valid": all(v["valid"] for c in configs.values() for v in c["validity"].values()),
        "configs": configs,
        "peak_ram_mb_benchmark_process": peak_ram_mb(),
    }
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tag = f"{args.tag}_" if args.tag else ""
    what = "-".join(names).replace("+", "_")
    if len(what) > 80:  # keep the path under the Windows limit; the JSON lists every config
        what = f"{args.retrieval.replace(',', '-')}_x_{args.fallback.replace(',', '-')}"
        if experiments != ["e0"]:
            what += f"_x_{'-'.join(experiments)}"
    invalid = "" if result["valid"] else "INVALID_"
    name = f"{dataset.stem}_{tag}{invalid}{args.split}_{what}_{datetime.now().strftime('%Y%m%dT%H%M%S')}.json"
    (out / name).write_text(
        json.dumps(result, indent=1, ensure_ascii=False, default=str), encoding="utf-8"
    )
    if args.llm_record:
        for cname, runs_calls in recorded.items():
            folder = Path(args.llm_record) / cname.replace("+", "_")
            folder.mkdir(parents=True, exist_ok=True)
            for i, calls in enumerate(runs_calls, start=1):
                (folder / f"run{i}.json").write_text(
                    json.dumps(calls, ensure_ascii=False), encoding="utf-8"
                )

    print(
        f"{args.split}: {len(queries)} queries, dataset {result['dataset_sha256']}, index {index_costs}"
    )
    for cname, cfg in configs.items():
        r = cfg["retrieval"]
        print(
            f"{cname:20} Hit@1 {r['hit@1']}  Hit@3 {r['hit@3']}  MRR {r['mrr@10']}  R@4 {r['recall@4']}  "
            f"R@{POOL} {r[f'recall@{POOL}']}  evidence {r['evidence_recall']}  precision {r['evidence_precision']}  "
            f"components {r['component_evidence_recall']}  "
            f"retrieve p50/p95 {cfg['retrieve_ms']['p50']}/{cfg['retrieve_ms']['p95']} ms  gate-dropped {r['gate_dropped_relevant']}"
        )
        if "answers_nollm" in cfg:
            print(f"{'':20} model off: {cfg['answers_nollm']['summary']}")
            print(f"{'':20} model off v2: {cfg['answers_nollm']['summary_v2']}")
        for i, sm in enumerate(cfg.get("answers_llm", {}).get("runs", []), 1):
            print(f"{'':20} model on run {i}: {sm}")
        for i, sm in enumerate(cfg.get("answers_llm", {}).get("runs_v2", []), 1):
            print(f"{'':20} model on run {i} v2: {sm}")
        for key, v in cfg.items():
            if key.startswith("vs_"):
                print(f"{'':20} {key}: {v}")
    print(
        f"peak RAM (benchmark process only; excludes Ollama and the app server): {result['peak_ram_mb_benchmark_process']} MB"
    )
    print(f"saved {out / name}")
    if not result["valid"]:
        bad = {
            c: v for c, cfg in configs.items() for k, v in cfg["validity"].items() if not v["valid"]
        }
        print(f"INVALID RUN (infrastructure, not a model result): {bad}")
        return 2
    return 0


CHUNKS: dict[str, Any] = {}

if __name__ == "__main__":
    sys.exit(main())
