# ruff: noqa: E501, S607  (dev script: long report lines; nvidia-smi is resolved from PATH on purpose)
"""Benchmark the local LLM through the app's own ModelProvider (GPU vs CPU).

Run from the repo root with the backend venv:
    backend\\.venv\\Scripts\\python scripts\\benchmark_llm.py [--model qwen3:1.7b] [--runs 3] [--modes gpu cpu]

Measures, per mode: cold load time, latency and tokens/s for representative support prompts,
structured-output validity, GPU offload share, Ollama process RAM, VRAM used, free system RAM.
Writes evaluation/results/llm_benchmark_<model>_<mode-list>_<timestamp>.json.
"""

import argparse
import json
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

import httpx  # noqa: E402
import psutil  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.llm import ChatMessage, LLMError  # noqa: E402
from app.llm.ollama import OllamaProvider  # noqa: E402

SYSTEM = (
    "You are a customer support assistant for an online store. Answer only from the "
    "provided context. If the context does not contain the answer, say you don't know."
)
CONTEXT = (
    "Context [returns_policy.md]: Items can be returned within 30 days of delivery if unused "
    "and in original packaging. Final-sale items and gift cards cannot be returned. Refunds are "
    "issued to the original payment method within 5-7 business days after the return is "
    "inspected. Return shipping is free for defective items; otherwise a flat fee applies."
)
PROMPTS = {
    "grounded_answer": [
        ChatMessage("system", SYSTEM),
        ChatMessage("user", f"{CONTEXT}\n\nQuestion: Can I return a gift card I bought last week?"),
    ],
    "order_explain": [
        ChatMessage("system", SYSTEM),
        ChatMessage(
            "user",
            "Tool result: order ORD-10002, status=shipped, carrier=SwiftShip, shipped 1 day ago, "
            "data source=cached (offline). Explain this to the customer in 2 sentences.",
        ),
    ],
}


class IntentGuess(BaseModel):
    # A Literal becomes a JSON-schema enum, which Ollama enforces during generation.
    # (A first run with a free-text field + description produced invented labels.)
    intent: Literal[
        "policy_question",
        "product_question",
        "order_status",
        "refund_request",
        "human_request",
        "out_of_scope",
    ]
    confidence: float = Field(ge=0, le=1)


INTENT_MSGS = [
    ChatMessage("system", "Classify the customer's message. Reply only with JSON."),
    ChatMessage("user", "hey where is my package ORD-10002?? it's been days"),
]


def ollama_ram_mb() -> dict[str, float]:
    """Ollama server + its llama-server runner (where the model actually lives).

    rss includes the memory-mapped model file (reclaimable by Windows);
    private is memory that only this process uses: the real cost.
    """
    rss = private = 0
    for p in psutil.process_iter(["name", "memory_info"]):
        name = (p.info["name"] or "").lower()
        if name.startswith(("ollama", "llama-server")):
            mi = p.info["memory_info"]
            rss += mi.rss
            private += getattr(mi, "private", 0)
    return {"rss": round(rss / 2**20), "private": round(private / 2**20)}


def vram_used_mb() -> int | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        return int(out.stdout.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def unload(base_url: str, model: str) -> None:
    httpx.post(f"{base_url}/api/generate", json={"model": model, "keep_alive": 0}, timeout=60)
    time.sleep(2)


def run_mode(mode: str, model: str, runs: int) -> dict:
    s = get_settings()
    llm = OllamaProvider(
        base_url=s.ollama_base_url,
        model=model,
        timeout_seconds=300,
        num_ctx=s.llm_num_ctx,
        temperature=s.llm_temperature,
        max_tokens=200,
        keep_alive="5m",
        force_cpu=(mode == "cpu"),
    )
    unload(s.ollama_base_url, model)
    baseline = {
        "vram_mb": vram_used_mb(),
        "ollama_ram_mb": ollama_ram_mb(),
        "free_ram_mb": round(psutil.virtual_memory().available / 2**20),
    }

    t0 = time.perf_counter()
    cold = llm.chat([ChatMessage("user", "Say OK.")], max_tokens=5)
    cold_wall_ms = (time.perf_counter() - t0) * 1000
    health = llm.health()
    loaded = {
        "vram_mb": vram_used_mb(),
        "ollama_ram_mb": ollama_ram_mb(),
        "free_ram_mb": round(psutil.virtual_memory().available / 2**20),
        "gpu_fraction": health.gpu_fraction,
    }

    samples: dict[str, list[dict]] = {}
    for name, msgs in PROMPTS.items():
        samples[name] = []
        for _ in range(runs):
            t = time.perf_counter()
            r = llm.chat(msgs)
            samples[name].append(
                {
                    "wall_ms": round((time.perf_counter() - t) * 1000),
                    "tok_s": round(r.tokens_per_second or 0, 1),
                    "prompt_tokens": r.prompt_tokens,
                    "completion_tokens": r.completion_tokens,
                    "text": r.content[:300],
                }
            )

    structured = {"valid": 0, "invalid": 0, "intents": [], "wall_ms": []}
    for _ in range(runs):
        t = time.perf_counter()
        try:
            parsed, _ = llm.structured(INTENT_MSGS, IntentGuess, max_tokens=60)
            structured["valid"] += 1
            structured["intents"].append(parsed.intent)
        except LLMError:
            structured["invalid"] += 1
        structured["wall_ms"].append(round((time.perf_counter() - t) * 1000))

    peak = {
        "vram_mb": vram_used_mb(),
        "ollama_ram_mb": ollama_ram_mb(),
        "free_ram_mb": round(psutil.virtual_memory().available / 2**20),
    }
    llm.close()

    summary = {
        name: {
            "median_wall_ms": statistics.median(x["wall_ms"] for x in rows),
            "median_tok_s": statistics.median(x["tok_s"] for x in rows),
        }
        for name, rows in samples.items()
    }
    return {
        "mode": mode,
        "cold_load": {"wall_ms": round(cold_wall_ms), "ollama_load_ms": round(cold.load_ms)},
        "baseline": baseline,
        "after_load": loaded,
        "after_runs": peak,
        "summary": summary,
        "structured_intent": structured,
        "samples": samples,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=get_settings().llm_model)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--modes", nargs="+", default=["gpu", "cpu"], choices=["gpu", "cpu"])
    args = ap.parse_args()

    vm = psutil.virtual_memory()
    report = {
        "model": args.model,
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        "machine": {"cpu": psutil.cpu_count(logical=True), "ram_total_mb": round(vm.total / 2**20)},
        "settings": {"num_ctx": get_settings().llm_num_ctx, "think": False, "max_tokens": 200},
        "results": [run_mode(m, args.model, args.runs) for m in args.modes],
    }

    out_dir = REPO / "evaluation" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    out = (
        out_dir
        / f"llm_benchmark_{args.model.replace(':', '-')}_{'-'.join(args.modes)}_{stamp}.json"
    )
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    for r in report["results"]:
        print(f"\n=== {args.model} [{r['mode'].upper()}] ===")
        print(
            f"cold load: {r['cold_load']['wall_ms']} ms wall (ollama load {r['cold_load']['ollama_load_ms']} ms)"
        )
        print(f"gpu offload fraction: {r['after_load']['gpu_fraction']}")
        for k in ("baseline", "after_load", "after_runs"):
            print(f"{k:11}: {r[k]}")
        for name, sm in r["summary"].items():
            print(f"{name:16}: median {sm['median_wall_ms']} ms, {sm['median_tok_s']} tok/s")
        si = r["structured_intent"]
        print(
            f"structured intent: {si['valid']} valid / {si['invalid']} invalid -> {si['intents']}, ms={si['wall_ms']}"
        )
        print(f"sample answer: {r['samples']['grounded_answer'][0]['text'][:200]!r}")
    print(f"\nSaved: {out.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
