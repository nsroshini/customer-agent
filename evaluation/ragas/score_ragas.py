# ruff: noqa: T201, E501  (report script)
"""RAGAS scores for the policy answers in a run_eval.py result file.

Metrics (both reference-free, so they need no hand-written answers):
- faithfulness: share of the answer's claims that the retrieved context supports
  (a judge LLM splits the answer into claims and checks each one).
- context_precision: how useful the retrieved chunks were for the answer, rank-weighted
  (RAGAS ContextPrecisionWithoutReference).

These complement, and don't replace, the suite's own deterministic checks (cited source,
numbers present in the source, expected phrases). The judge is itself a model and can be
wrong; scores are best compared between runs judged by the same judge.

Runs in its own environment (see requirements.txt next to this file):

    python -m venv evaluation\\ragas\\.venv
    evaluation\\ragas\\.venv\\Scripts\\python -m pip install -r evaluation\\ragas\\requirements.txt
    evaluation\\ragas\\.venv\\Scripts\\python evaluation\\ragas\\score_ragas.py <result.json> --dry-run
    evaluation\\ragas\\.venv\\Scripts\\python evaluation\\ragas\\score_ragas.py <result.json>

The default judge is free and local: qwen3:4b through Ollama (`ollama pull qwen3:4b`).
--judge-base-url points at any other OpenAI-compatible server. --judge-provider anthropic or
openai uses a paid API. --dry-run counts the judge calls and makes none.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
ENV_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY")


def load_env_keys() -> None:
    """Take API keys from the repo's .env if they aren't in the environment already."""
    env = REPO / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if sep and key in ENV_KEYS and value and not os.environ.get(key):
            os.environ[key] = value


def samples(
    result: dict[str, Any], modes: set[str], answer_modes: set[str]
) -> list[dict[str, Any]]:
    out = []
    for run_mode, block in result["modes"].items():
        if run_mode not in modes:
            continue
        for row in block["rows"]:
            for i, turn in enumerate(row["out"].get("turns", [])):
                rag = turn.get("rag")
                if not rag or rag.get("mode") not in answer_modes:
                    continue
                if not rag.get("contexts") or not rag.get("answer"):
                    continue
                out.append(
                    {
                        "id": row["id"] + (f"#{i + 1}" if i else ""),
                        "category": row["cat"],
                        "run_mode": run_mode,
                        "answer_mode": rag["mode"],
                        "user_input": rag["question"],
                        "response": rag["answer"],
                        "retrieved_contexts": rag["contexts"],
                    }
                )
    return out


def make_judge(provider: str, model: str, max_tokens: int, base_url: str | None = None) -> Any:
    from ragas.llms import llm_factory

    if provider == "anthropic":
        from anthropic import AsyncAnthropic

        # ragas only sends temperature/top_p when set explicitly, and instructor uses
        # tool_choice "auto" on models that reject a forced tool choice.
        return llm_factory(
            model, provider="anthropic", client=AsyncAnthropic(), max_tokens=max_tokens
        )
    from openai import AsyncOpenAI

    if provider == "ollama":  # free and local (the default)
        client = AsyncOpenAI(base_url=base_url or "http://127.0.0.1:11434/v1", api_key="ollama")
    elif base_url:  # any OpenAI-compatible server, e.g. a hosted free tier
        client = AsyncOpenAI(base_url=base_url, api_key=os.environ.get("JUDGE_API_KEY") or "none")
    else:
        client = AsyncOpenAI()
    return llm_factory(model, provider="openai", client=client, max_tokens=max_tokens)


async def score_all(items: list[dict[str, Any]], judge: Any, concurrency: int) -> None:
    from ragas.metrics.collections import ContextPrecisionWithoutReference, Faithfulness

    metrics = {
        "faithfulness": Faithfulness(llm=judge),
        "context_precision": ContextPrecisionWithoutReference(llm=judge),
    }
    sem = asyncio.Semaphore(concurrency)
    done = 0

    async def one(item: dict[str, Any]) -> None:
        nonlocal done
        async with sem:
            for name, metric in metrics.items():
                try:
                    result = await metric.ascore(
                        user_input=item["user_input"],
                        response=item["response"],
                        retrieved_contexts=item["retrieved_contexts"],
                    )
                    item[name] = None if result.value is None else round(float(result.value), 4)
                except Exception as exc:  # recorded per sample, never hidden
                    item[name] = None
                    item[f"{name}_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            done += 1
            print(
                f"  {done}/{len(items)} {item['id']:10} faithfulness={item['faithfulness']} context_precision={item['context_precision']}",
                flush=True,
            )

    await asyncio.gather(*(one(i) for i in items))


def summarise(items: list[dict[str, Any]]) -> dict[str, Any]:
    def stats(values: list[float]) -> dict[str, Any]:
        if not values:
            return {"n": 0}
        return {
            "n": len(values),
            "mean": round(statistics.mean(values), 4),
            "median": round(statistics.median(values), 4),
            "min": round(min(values), 4),
            "share_below_0_8": round(sum(v < 0.8 for v in values) / len(values), 3),
        }

    summary: dict[str, Any] = {}
    groups = sorted({(i["run_mode"], i["answer_mode"]) for i in items})
    for run_mode, answer_mode in groups:
        group = [i for i in items if i["run_mode"] == run_mode and i["answer_mode"] == answer_mode]
        summary[f"{run_mode}/{answer_mode}"] = {
            name: stats([i[name] for i in group if i.get(name) is not None])
            for name in ("faithfulness", "context_precision")
        } | {"errors": sum(1 for i in group if any(k.endswith("_error") for k in i))}
    return summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("result", help="a run_eval.py result JSON")
    ap.add_argument("--modes", default="llm", help="run modes to score (llm, nollm)")
    ap.add_argument(
        "--answers",
        default="generated",
        help="answer modes to score: generated (model-worded), extractive (quoted source)",
    )
    ap.add_argument("--judge-provider", choices=["ollama", "openai", "anthropic"], default="ollama")
    ap.add_argument("--judge-model", default="qwen3:4b")
    ap.add_argument(
        "--judge-base-url",
        help="OpenAI-compatible endpoint for the judge (key in JUDGE_API_KEY if it needs one)",
    )
    ap.add_argument("--judge-max-tokens", type=int, default=8192)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="score only the first N samples")
    ap.add_argument("--dry-run", action="store_true", help="count samples; make no calls")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    path = Path(args.result)
    result = json.loads(path.read_text(encoding="utf-8"))
    items = samples(
        result,
        {m.strip() for m in args.modes.split(",")},
        {m.strip() for m in args.answers.split(",")},
    )
    if args.limit:
        items = items[: args.limit]
    llm = result["config"]["llm"]
    print(f"{len(items)} answers to score from {path.name} ({llm['provider']} / {llm['model']})")
    if not items:
        print(
            "Nothing to score. Result files from before RAGAS support don't record contexts; re-run run_eval.py."
        )
        return 1
    if args.dry_run:
        # Faithfulness: 2 judge calls per answer; context precision: 1 per retrieved chunk.
        calls = sum(2 + len(i["retrieved_contexts"]) for i in items)
        print(
            f"Dry run: about {calls} judge calls with {args.judge_provider} / {args.judge_model}."
        )
        return 0

    load_env_keys()
    judge = make_judge(
        args.judge_provider, args.judge_model, args.judge_max_tokens, args.judge_base_url
    )
    t0 = time.perf_counter()
    asyncio.run(score_all(items, judge, args.concurrency))
    report = {
        "source": path.name,
        "answering_model": f"{llm['provider']} / {llm['model']}",
        "judge": f"{args.judge_provider} / {args.judge_model}",
        "metrics": ["faithfulness", "context_precision_without_reference"],
        "wall_s": round(time.perf_counter() - t0, 1),
        "summary": summarise(items),
        "samples": items,
    }
    out = path.with_name(path.stem + f"_ragas-{args.judge_model.replace(':', '-')}.json")
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
    print(f"Saved {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
