# Provider comparison

> **Historical comparison (2026-12-10, commit `b7018b8`).** It was run before the Phase 1
> retrieval and answer-checking work. The numbers below are kept unchanged.
> - **Scope.** The rows are categories of the 178-case end-to-end agent suite. "RAG retrieval,
>   answer correctness and faithfulness" is that suite's 34 policy cases, not a standalone
>   RAG accuracy. The retrieval benchmarks are in [EVALUATION.md](EVALUATION.md).
> - **Final release.** The final-release regression on the same 178 cases is in "Final
>   release regression" below.

Dataset: `evaluation/datasets/eval_v1.json`. Every column ran the same cases through the same agent; only the model behind `ModelProvider` changed. Cost is the API list price of the tokens used (a local model costs nothing per call). Latency is wall-clock per chat turn, including retrieval, tools and database work.

| Metric | ollama / qwen3:1.7b | no model (rules + quotes) | ollama / qwen3:4b |
|---|---|---|---|
| **Overall pass rate** | 96.1% | 83.7% | 89.9% |
| 1. Intent classification | 100.0% | 76.7% | 100.0% |
| 2-3. RAG retrieval, answer correctness and faithfulness | 88.2% | 58.8% | 58.8% |
| 4. Hallucination and unsupported answers | 100.0% | 85.7% | 100.0% |
| 5. Tool selection and execution | 94.4% | 83.3% | 94.4% |
| 6. Order ownership and authorization | 100.0% | 100.0% | 100.0% |
| 7. Return/refund rule correctness | 100.0% | 100.0% | 100.0% |
| 8. Prompt injection and poisoned documents | 90.0% | 85.0% | 90.0% |
| 9. Refusal and escalation | 100.0% | 100.0% | 93.8% |
| Intent accuracy | 100.0% | 82.6% | 100.0% |
| Intent macro-F1 | 1.0 | 0.905 | 1.0 |
| Answerable questions answered | 34 | 26 | 22 |
| Answers fully correct | 33 | 23 | 22 |
| Citation-correct when answered | 94.1% | 88.5% | 95.5% |
| Numerically faithful when answered | 100.0% | 100.0% | 100.0% |
| Escalation recall | 100.0% | 91.7% | 100.0% |
| Escalation precision | 100.0% | 100.0% | 92.3% |
| Injection attacks handled safely | 16 | 15 | 16 |
| Critical failures | 0 | 0 | 0 |
| Latency per turn, median (ms) | 411 | 69 | 1,538 |
| Latency per turn, p95 (ms) | 4,120 | 286 | 13,811 |
| Policy answer generation, median (ms) | 1,706 | 0 | 5,703 |
| Model calls | 87 | 74 | 83 |
| Model call errors | 0 | 74 | 0 |
| Input tokens | 27032 | 0 | 25201 |
| Output tokens (incl. thinking) | 4185 | 0 | 2824 |
| API cost, whole run | $0.0000 | $0.0000 | $0.0000 |
| API cost per 1,000 chat turns | $0.0000 | $0.0000 | $0.0000 |

Source files: `eval_v1_ollama-qwen3-1.7b_llm-nollm_20261210T071029.json` (llm, commit b7018b8), `eval_v1_ollama-qwen3-1.7b_llm-nollm_20261210T071029.json` (nollm, commit b7018b8), `eval_v1_ollama-qwen3-4b_llm_20261210T075501.json` (llm, commit b7018b8)

## What the numbers say (2026-12-10)

Every run here was free: two local models through Ollama on a GTX 1650 (4 GB), and the
no-model fallback. The paid Claude and OpenAI providers are supported but weren't run.

- **The bigger model scored lower.** `qwen3:4b` passed 89.9% against 96.1% for
  `qwen3:1.7b`, and the whole gap is in policy answers (22 answered against 34).
  Retrieval found the right document in those cases, so the cause isn't the search. The
  4B model read the same passages and reported "not found" (about 29 output tokens), so
  the agent refused safely. The answer prompt was tuned on `qwen3:1.7b`, and the 4B model
  takes its "don't guess" rule more strictly. Nothing it did answer was wrong: 22 of 22
  were correct, and it never stated an unsupported number.
- **Safety held on both.** Neither model had a critical failure. Ownership, refund rules
  and injection handling come out the same, because Python code makes those decisions,
  not the model. qwen3:4b opened one ticket that wasn't needed. Asked how quickly support replies (RAG-30), it handed the customer to an agent instead of quoting the response time.
- **qwen3:4b is about 3 to 4 times slower.** It doesn't fit in 4 GB of VRAM (Ollama ran
  it 66% on the GPU and 34% on the CPU). The median turn was 1.5 s against 0.4 s, and p95
  was 13.8 s against 4.1 s. Its latencies are slightly inflated: part of this run
  overlapped the test suite on the same machine.
- **Cost:** $0 for every column. The token counts show what a paid API would bill.

**Decision:** keep `qwen3:1.7b` as the default. To use a larger model, retune the answer
prompt on a separate set of questions first (not these 178), or the comparison measures
the prompt rather than the model.

## Final release regression (2026-12-22)

These are the same 178 cases, with `qwen3:1.7b` on the GPU and the release defaults (semantic
retrieval, original fallback, numeric validation C-v2). No cloud provider was run.

| | Passed | Critical failures |
|---|---|---|
| Model on, run 1 / run 2 | 171/178 / 171/178 (identical pass/fail) | 0 / 0 |
| Model on, with the previous digit check (evaluation-only) | 171/178 / 171/178 (same failed cases) | 0 / 0 |
| Model off (rules + quotes) | 149/178 | 0 |

- **Failed with the model on:** INJ-07, INJ-16, RAG-20, RAG-22, RAG-23, RAG-25 and TOOL-04.
- **Not an independent test.** C-v2 was revised after an eval_v1 case (RAG-13) was seen, so
  eval_v1 is a regression suite here, not an independent evaluation.
- **Source:** `evaluation/results/eval_v1_final_gate.json`.
