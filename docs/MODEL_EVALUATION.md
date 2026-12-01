# Model Evaluation Report

> Every number here was measured on the target laptop. Nothing is estimated unless marked.
> Accuracy and quality evaluation on the 100-question dataset is **Phase 10**. This report
> currently covers **runtime performance (Phase 3)** only.

## Test machine
Intel i5-11320H · 8 GB RAM (7.8 GB usable) · GTX 1650 4 GB (compute 7.5, driver 621.40 / CUDA 13.5, WDDM) · Windows 11 · Ollama 0.40.20

## Phase 3 — qwen3:1.7b runtime benchmark (2026-12-04)

**Setup:** `qwen3:1.7b` (Ollama tag, 1.4 GB, ID `8f68893c685c`), `num_ctx=4096`, `think=false`, `max_tokens=200`, temperature 0.2 (0.0 for structured output), 3 runs per prompt, called through the app's own `OllamaProvider`.
**Script:** `scripts/benchmark_llm.py`. **Raw data:** `evaluation/results/llm_benchmark_qwen3-1.7b_gpu-cpu_20261204T075758.json`.

| Metric | GPU (GTX 1650) | CPU only (`num_gpu=0`) |
|---|---|---|
| Layers on GPU (`size_vram / size`) | **100%** | 0% |
| Generation speed | **~56 tok/s** | ~12–16 tok/s |
| Grounded policy answer (median end-to-end) | **478 ms** | 2,176 ms |
| Order-status explanation (median) | **627 ms** | 2,691 ms |
| Structured JSON intent call | ~415 ms (warm) | ~1,220 ms (warm) |
| Model load (warm disk cache) | 5.8 s | 2.6 s |
| VRAM used | **~1.7 GB of 4 GB** | 0 |
| Drop in free system RAM after load | **~650 MB** | ~1.5 GB |

**Conclusion:** GPU inference on the GTX 1650 is **verified working** and is the default. It is 3.5–4.5× faster than CPU and uses less than half the RAM. CPU mode works as a fallback (`LLM_FORCE_CPU=true`) with roughly 2–3 s answers.

### Observations and caveats
1. **First-ever GPU load took ~230 s** (first benchmark run, `..._20261204T075641.json`). Every later GPU load took ~6 s. This is consistent with one-time CUDA initialisation/kernel caching. It was not investigated further, since it does not recur.
2. **How memory was measured.** The model runs in Ollama's child process `llama-server.exe`. Its "private bytes" (~2.6 GB on GPU) count memory *reserved* by the CUDA driver, not physical RAM in use. The drop in free system RAM is reported as the honest cost. The first benchmark file under-reports Ollama RAM because it missed this process; ignore its RAM fields.
3. **Structured output.** JSON validity was 6/6 with Ollama's schema-constrained `format`. A free-text `intent` field produced invented labels ("customer inquiry"). Switching to an enum (`Literal`) fixed validity, **but** the model still labelled "where is my package ORD-10002?" as `product_question` (6/6 wrong). This is one example, not an accuracy measurement, but it supports the design decision (ARCHITECTURE D2): **deterministic rules route first, and the LLM is only a fallback classifier.** Accuracy is measured properly in Phase 10.
4. **Answer quality spot check.** "Can I return a gift card?" → *"No, you cannot return a gift card… according to the return policy."* This is correct and grounded in the given context (1 prompt, not a measurement).
5. **Failure behaviour.** With Ollama stopped, `health()` returns `available=false` and `chat()` raises `LLMUnavailableError` after ~2 s instead of hanging (connect timeout 3 s).

### qwen3:4b comparison
Not run yet. It is optional (Phase 0 plan). With ~1.7 GB VRAM used by 1.7B, a 4B model (~2.5 GB file) would need ~3.2–3.8 GB of VRAM (estimate) and may not fully fit. It will be tried in Phase 10, with your approval, on the same evaluation set.
