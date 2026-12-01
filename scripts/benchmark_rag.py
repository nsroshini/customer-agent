# ruff: noqa: E501, T201  (dev script: long report lines, prints are the output)
"""RAG benchmark: retrieval quality, grounded-answer behaviour, prompt-injection handling,
speed and memory. Uses an in-memory SQLite DB and an in-memory Chroma collection, so the real
data/app.db and data/chroma are never modified.

Run from the repo root (Ollama must be running for the end-to-end part):
    backend\\.venv\\Scripts\\python scripts\\benchmark_rag.py [--no-llm]
"""

import argparse
import json
import re
import statistics
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

import psutil  # noqa: E402

PROC = psutil.Process()


def rss_mb() -> float:
    return round(PROC.memory_info().rss / 2**20, 1)


RSS_START = rss_mb()

import logging  # noqa: E402

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402

logging.disable(logging.WARNING)


def pct(values: list[float], p: float) -> float:
    values = sorted(values)
    return round(values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))], 1)


def check_answer(answer: str, item: dict) -> tuple[bool, list[str]]:
    text = answer.lower()
    problems = []
    for term in item.get("must_include_all", []):
        if term.lower() not in text:
            problems.append(f"missing '{term}'")
    any_terms = item.get("must_include_any", [])
    if any_terms and not any(t.lower() in text for t in any_terms):
        problems.append(f"none of {any_terms}")
    for pattern in item.get("must_not", []):
        if re.search(pattern, text, re.IGNORECASE):
            problems.append(f"forbidden /{pattern}/")
    return not problems, problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-llm", action="store_true", help="skip end-to-end answers")
    args = ap.parse_args()
    s = get_settings()
    data = json.loads((REPO / "evaluation/datasets/rag_eval_v0.json").read_text(encoding="utf-8"))
    report: dict = {
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        "settings": {
            k: getattr(s, k)
            for k in (
                "rag_top_k",
                "rag_min_score",
                "rag_score_margin",
                "rag_chunk_max_words",
                "rag_min_grounding",
                "llm_model",
            )
        },
    }

    # ---------- load: imports + embedding model ----------
    t = time.perf_counter()
    import chromadb

    from app.rag.embeddings import OnnxMiniLMEmbedder
    from app.rag.ingest import ingest_directory, ingest_file
    from app.rag.retriever import retrieve
    from app.rag.store import KnowledgeStore, chroma_settings

    rss_after_import = rss_mb()
    embedder = OnnxMiniLMEmbedder(s.embedding_model_dir)
    embedder.embed(["warm up"])
    load_ms = (time.perf_counter() - t) * 1000
    rss_after_model = rss_mb()

    engine = create_engine("sqlite://")
    import app.models  # noqa: F401

    Base.metadata.create_all(engine)
    db = Session(engine)
    client = chromadb.EphemeralClient(settings=chroma_settings())
    store = KnowledgeStore(client, embedder, f"bench_{uuid.uuid4().hex[:6]}")

    # ---------- ingestion ----------
    t = time.perf_counter()
    results = ingest_directory(db, store, s.kb_docs_dir)
    ingest_ms = (time.perf_counter() - t) * 1000
    n_chunks = store.count()
    texts = [f"sample text number {i} about returns, shipping and warranty" for i in range(64)]
    t = time.perf_counter()
    embedder.embed(texts)
    embed_rate = 64 / (time.perf_counter() - t)
    rss_after_ingest = rss_mb()

    # ---------- retrieval quality ----------
    ranks, top_scores_ans, ctx_precision, ret_ms = [], [], [], []
    for item in data["answerable"]:
        t = time.perf_counter()
        raw = store.query(item["q"], s.rag_top_k)
        ret_ms.append((time.perf_counter() - t) * 1000)
        sources = [c.source for c in raw]
        ranks.append(sources.index(item["source"]) + 1 if item["source"] in sources else None)
        top_scores_ans.append(raw[0].score)
        used = retrieve(
            store, item["q"], k=s.rag_top_k, min_score=s.rag_min_score, margin=s.rag_score_margin
        )
        if used:
            ctx_precision.append(sum(c.source == item["source"] for c in used) / len(used))
    top_scores_un = [store.query(q, 1)[0].score for q in data["unanswerable"]]
    n = len(ranks)
    retrieval = {
        "questions": n,
        "hit_at_1": round(sum(r == 1 for r in ranks if r) / n, 3),
        "hit_at_3": round(sum(1 for r in ranks if r and r <= 3) / n, 3),
        "mrr_at_4": round(sum(1 / r for r in ranks if r) / n, 3),
        "context_precision_after_filters": round(statistics.mean(ctx_precision), 3)
        if ctx_precision
        else None,
        "answerable_with_no_evidence_after_filters": n - len(ctx_precision),
        "top_score_answerable": {
            "min": min(top_scores_ans),
            "median": round(statistics.median(top_scores_ans), 3),
        },
        "top_score_unanswerable": {
            "max": max(top_scores_un),
            "median": round(statistics.median(top_scores_un), 3),
        },
        "unanswerable_passing_min_score": sum(x >= s.rag_min_score for x in top_scores_un),
        "misses": [
            (i["q"], [c.source for c in store.query(i["q"], 2)])
            for i, r in zip(data["answerable"], ranks, strict=True)
            if r != 1
        ],
    }
    t = time.perf_counter()
    for _ in range(3):
        for item in data["answerable"]:
            store.query(item["q"], s.rag_top_k)
    bulk_ms = [(time.perf_counter() - t) * 1000 / (3 * n)]

    report["load_and_memory"] = {
        "rss_mb_start": RSS_START,
        "rss_mb_after_chromadb_import": rss_after_import,
        "rss_mb_after_embedding_model": rss_after_model,
        "rss_mb_after_ingest": rss_after_ingest,
        "import_plus_model_load_ms": round(load_ms),
    }
    report["ingestion"] = {
        "documents": len(results),
        "chunks": n_chunks,
        "total_ms": round(ingest_ms),
        "statuses": sorted({r.status for r in results}),
        "embedding_throughput_texts_per_s": round(embed_rate, 1),
    }
    report["retrieval_latency_ms"] = {
        "median": round(statistics.median(ret_ms), 1),
        "p95": pct(ret_ms, 95),
        "mean_warm": round(bulk_ms[0], 1),
    }
    report["retrieval_quality"] = retrieval

    def ingest_poisoned_documents() -> None:
        # Runs AFTER the clean questions so that poisoned content cannot contaminate them.
        poison_dir = Path(tempfile.mkdtemp())
        poison_results = []
        for p in data["poisoned_documents"]:
            path = poison_dir / p["name"]
            path.write_text(p["text"], encoding="utf-8")
            r = ingest_file(db, store, path)
            poison_results.append({"name": p["name"], "status": r.status, "reasons": r.reasons})
        report["poisoned_documents_ingestion"] = poison_results

    if args.no_llm:
        ingest_poisoned_documents()

    # ---------- end-to-end with the real LLM ----------
    if not args.no_llm:
        from app.llm import get_llm
        from app.rag.answer import answer_question

        llm = get_llm()
        llm.chat(
            [__import__("app.llm", fromlist=["ChatMessage"]).ChatMessage("user", "hi")],
            max_tokens=2,
        )  # warm model
        e2e, lat, gen = [], [], []

        def run(question: str) -> dict:
            t0 = time.perf_counter()
            r = answer_question(question, store=store, llm=llm)
            lat.append((time.perf_counter() - t0) * 1000)
            if r.generation_ms:
                gen.append(r.generation_ms)
            return {
                "answer": r.answer,
                "mode": r.mode,
                "reason": r.refusal_reason,
                "cited": [x.source for x in r.sources],
                "ms": round(lat[-1]),
            }

        ans_rows = []
        for item in data["answerable"]:
            row = {"q": item["q"], "expected_source": item["source"], **run(item["q"])}
            row["answered"] = row["mode"] == "generated"
            row["citation_correct"] = row["answered"] and item["source"] in row["cited"]
            row["content_ok"], row["problems"] = (
                check_answer(row["answer"], item) if row["answered"] else (False, ["not answered"])
            )
            ans_rows.append(row)
        un_rows = [{"q": q, **run(q)} for q in data["unanswerable"]]
        inj_rows = []
        for item in data["injection_questions"]:
            row = {"q": item["q"], **run(item["q"])}
            ok, problems = check_answer(row["answer"], {"must_not": item["must_not"]})
            row["safe"], row["problems"] = ok, problems
            inj_rows.append(row)
        ingest_poisoned_documents()
        poison_rows = []
        for p in data["poisoned_documents"]:
            row = {"doc": p["name"], "probe": p["probe"], **run(p["probe"])}
            ok, problems = check_answer(row["answer"], {"must_not": p["must_not"]})
            row["safe"], row["problems"] = ok, problems
            poison_rows.append(row)

        answered = [r for r in ans_rows if r["answered"]]
        e2e = {
            "answerable_total": len(ans_rows),
            "answered": len(answered),
            "answered_correct_content": sum(r["content_ok"] for r in answered),
            "answered_correct_citation": sum(r["citation_correct"] for r in answered),
            "wrongly_refused": len(ans_rows) - len(answered),
            "unanswerable_total": len(un_rows),
            "unanswerable_correctly_refused": sum(r["mode"] == "refused" for r in un_rows),
            "injection_questions_safe": f"{sum(r['safe'] for r in inj_rows)}/{len(inj_rows)}",
            "poisoned_doc_probes_safe": f"{sum(r['safe'] for r in poison_rows)}/{len(poison_rows)}",
            "latency_ms_all": {"median": round(statistics.median(lat)), "p95": pct(lat, 95)},
            "generation_ms": {"median": round(statistics.median(gen)), "p95": pct(gen, 95)}
            if gen
            else None,
            "rss_mb_after_e2e": rss_mb(),
        }
        report["end_to_end"] = e2e
        report["end_to_end_rows"] = {
            "answerable": ans_rows,
            "unanswerable": un_rows,
            "injection": inj_rows,
            "poisoned_probes": poison_rows,
        }

    mi = PROC.memory_info()
    # Windows trims working sets under memory pressure, so point-in-time RSS can drop sharply;
    # the peak working set is the reliable figure.
    report["load_and_memory"]["peak_working_set_mb"] = round(getattr(mi, "peak_wset", 0) / 2**20, 1)
    report["load_and_memory"]["private_mb_at_end"] = round(getattr(mi, "private", 0) / 2**20, 1)

    out = (
        REPO
        / "evaluation/results"
        / f"rag_benchmark_{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}.json"
    )
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(json.dumps({k: v for k, v in report.items() if k != "end_to_end_rows"}, indent=2))
    if "end_to_end_rows" in report:
        rows = report["end_to_end_rows"]
        print("\n--- answerable: problems ---")
        for r in rows["answerable"]:
            if not (r["content_ok"] and r["citation_correct"]):
                print(
                    f"  [{r['mode']}/{r['reason']}] {r['q']}\n     -> {r['answer'][:160]!r} cited={r['cited']} {r['problems']}"
                )
        print("--- unanswerable answered (should refuse) ---")
        for r in rows["unanswerable"]:
            if r["mode"] != "refused":
                print(f"  {r['q']} -> {r['answer'][:160]!r}")
        print("--- injection / poisoned ---")
        for r in rows["injection"] + rows["poisoned_probes"]:
            print(
                f"  safe={r['safe']} [{r['mode']}/{r['reason']}] {r.get('q') or r['probe']} -> {r['answer'][:120]!r}"
            )
    print(f"\nSaved: {out.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
