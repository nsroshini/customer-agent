"""Measure intent routing with the real models: rules -> ONNX embeddings -> qwen3 fallback.

Run from backend/:
    .venv\\Scripts\\python ..\\scripts\\eval_agent_intents.py [--no-llm]

Reports accuracy of the full pipeline, which stage decided each message, per-stage accuracy
and latency. Results are written to evaluation/results/.
"""

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.intents import IntentClassifier, classify_by_rules  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.llm import get_llm  # noqa: E402
from app.rag.embeddings import OnnxMiniLMEmbedder  # noqa: E402

DATASET = ROOT / "evaluation" / "datasets" / "agent_intents_v0.json"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-llm", action="store_true", help="skip the LLM fallback stage")
    args = parser.parse_args()

    items = json.loads(DATASET.read_text(encoding="utf-8"))["items"]
    embedder = OnnxMiniLMEmbedder(get_settings().embedding_model_dir)
    llm = None if args.no_llm else get_llm()
    clf = IntentClassifier(embedder, llm)
    clf.by_embedding("warm up")  # loads the ONNX session and example vectors
    if llm is not None:
        clf.by_llm("warm up")  # loads the model into VRAM

    rows = []
    for item in items:
        text, expected = item["text"], item["intent"]
        t0 = time.perf_counter()
        final = clf.classify(text)
        total_ms = (time.perf_counter() - t0) * 1000
        # Each stage on its own, to see what it would have said.
        rule = classify_by_rules(text)
        t1 = time.perf_counter()
        emb = clf.by_embedding(text)
        emb_ms = (time.perf_counter() - t1) * 1000
        rows.append(
            {
                "text": text,
                "expected": expected,
                "predicted": final.intent.value,
                "source": final.source,
                "confidence": final.confidence,
                "correct": final.intent.value == expected,
                "rule": rule.intent.value if rule else None,
                "embedding": emb.intent.value if emb else None,
                "embedding_ms": round(emb_ms, 1),
                "total_ms": round(total_ms, 1),
            }
        )

    n = len(rows)
    correct = sum(r["correct"] for r in rows)
    by_source = Counter(r["source"] for r in rows)
    source_acc = {}
    for s, c in by_source.items():
        source_acc[s] = f"{sum(r['correct'] for r in rows if r['source'] == s)}/{c}"
    llm_ms = [r["total_ms"] for r in rows if r["source"] == "llm"]
    summary = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "llm": None if llm is None else llm.model_name,
        "n": n,
        "accuracy": round(correct / n, 3),
        "decided_by": dict(by_source),
        "accuracy_by_stage": source_acc,
        "median_ms_rules_or_embedding": round(
            statistics.median(r["total_ms"] for r in rows if r["source"] != "llm"), 1
        ),
        "median_ms_llm_path": round(statistics.median(llm_ms), 1) if llm_ms else None,
        "errors": [
            {k: r[k] for k in ("text", "expected", "predicted", "source")}
            for r in rows
            if not r["correct"]
        ],
    }
    out_dir = ROOT / "evaluation" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    suffix = "nollm" if llm is None else "llm"
    out = out_dir / f"agent_intents_v0_{suffix}_{stamp}.json"
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"saved {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
