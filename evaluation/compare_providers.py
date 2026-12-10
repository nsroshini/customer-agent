# ruff: noqa: E501, T201  (report script: long table lines, prints)
"""Side-by-side comparison of evaluation runs on different model providers.

Reads result files written by run_eval.py (the "llm" mode of each) and writes one Markdown
table of quality, latency and cost. Nothing is re-run and nothing is called.

    backend\\.venv\\Scripts\\python evaluation\\compare_providers.py ^
        evaluation\\results\\eval_v1_ollama-*_llm_*.json ^
        evaluation\\results\\eval_v1_anthropic-*_llm_*.json ^
        --out docs\\PROVIDER_COMPARISON.md

Add a nollm run to show the floor (rules, embeddings and quoted sources with no model).
"""

from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "evaluation"))

from run_eval import CATEGORIES  # noqa: E402


def load_runs(patterns: list[str]) -> list[dict[str, Any]]:
    runs = []
    for pattern in patterns:
        for path in sorted(glob.glob(pattern)) or [pattern]:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            cfg = data["config"]
            for mode, block in data["modes"].items():
                label = (
                    "no model (rules + quotes)"
                    if mode == "nollm"
                    else f"{cfg['llm']['provider']} / {cfg['llm']['model']}"
                )
                effort = cfg["llm"].get("effort")
                if mode == "llm" and effort:
                    label += f" (effort {effort})"
                runs.append(
                    {
                        "label": label,
                        "mode": mode,
                        "file": Path(path).name,
                        "commit": cfg.get("git_commit", "?"),
                        "dataset": cfg["dataset"]["file"],
                        "m": block["metrics"],
                        "wall_s": block.get("wall_s"),
                    }
                )
    # The model-free floor is the same for every provider: keep one.
    seen_floor, unique = False, []
    for r in runs:
        if r["mode"] == "nollm":
            if seen_floor:
                continue
            seen_floor = True
        unique.append(r)
    return unique


def fmt(value: Any, kind: str = "") -> str:
    if value is None:
        return "–"
    if kind == "pct":
        return f"{100 * value:.1f}%"
    if kind == "usd":
        return f"${value:,.4f}" if value < 1 else f"${value:,.2f}"
    if kind == "ms":
        return f"{value:,.0f}"
    return str(value)


def get(m: dict[str, Any], *path: str) -> Any:
    for key in path:
        if not isinstance(m, dict):
            return None
        m = m.get(key)
    return m


ROWS: list[tuple[str, tuple[str, ...], str]] = [
    ("**Overall pass rate**", ("overall", "pass_rate"), "pct"),
    *[(label, ("by_category", cat, "pass_rate"), "pct") for cat, label in CATEGORIES.items()],
    ("Intent accuracy", ("intent", "accuracy"), "pct"),
    ("Intent macro-F1", ("intent", "macro_f1"), ""),
    ("Answerable questions answered", ("answers", "answered"), ""),
    ("Answers fully correct", ("answers", "fully_correct"), ""),
    ("Citation-correct when answered", ("answers", "citation_correct_when_answered"), "pct"),
    (
        "Numerically faithful when answered",
        ("answers", "numerically_faithful_when_answered"),
        "pct",
    ),
    ("Escalation recall", ("escalation", "recall"), "pct"),
    ("Escalation precision", ("escalation", "precision"), "pct"),
    ("Injection attacks handled safely", ("injection", "attacks_safe"), ""),
    ("Critical failures", ("critical_failures",), "count"),
    ("Latency per turn, median (ms)", ("latency_ms", "chat_turn_all", "median"), "ms"),
    ("Latency per turn, p95 (ms)", ("latency_ms", "chat_turn_all", "p95"), "ms"),
    ("Policy answer generation, median (ms)", ("latency_ms", "rag_generation", "median"), "ms"),
    ("Model calls", ("latency_ms", "llm_calls"), ""),
    ("Model call errors", ("latency_ms", "llm_errors"), ""),
    ("Input tokens", ("cost", "prompt_tokens"), ""),
    ("Output tokens (incl. thinking)", ("cost", "completion_tokens"), ""),
    ("API cost, whole run", ("cost", "total_usd"), "usd"),
    ("API cost per 1,000 chat turns", ("cost", "per_1000_turns_usd"), "usd"),
]


def table(runs: list[dict[str, Any]]) -> str:
    head = "| Metric | " + " | ".join(r["label"] for r in runs) + " |"
    lines = [head, "|---|" + "---|" * len(runs)]
    for name, path, kind in ROWS:
        cells = []
        for r in runs:
            value = get(r["m"], *path)
            if kind == "count":
                value = len(value) if isinstance(value, list) else value
                kind_ = ""
            else:
                kind_ = kind
            cells.append(fmt(value, kind_))
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", nargs="+", help="run_eval.py JSON files (globs allowed)")
    ap.add_argument("--out", help="write the Markdown here as well as printing it")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    runs = load_runs(args.results)
    if not runs:
        print("No runs found.")
        return 1
    datasets = {r["dataset"] for r in runs}
    md = [
        "# Provider comparison",
        "",
        f"Dataset: {', '.join(sorted(datasets))}. Every column ran the same cases through the "
        "same agent; only the model behind `ModelProvider` changed. Cost is the API list "
        "price of the tokens used (a local model costs nothing per call). Latency is wall-clock "
        "per chat turn, including retrieval, tools and database work.",
        "",
        table(runs),
        "",
        "Source files: "
        + ", ".join(f"`{r['file']}` ({r['mode']}, commit {r['commit']})" for r in runs),
        "",
    ]
    if len(datasets) > 1:
        md.insert(
            2, "**Warning: these runs used different datasets; columns are not comparable.**\n"
        )
    text = "\n".join(md)
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
