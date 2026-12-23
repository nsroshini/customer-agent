# Phase 1F runs, 2026-12-22

Every run of `evaluation/phase1f_bench.py`, in order. Kept results are in `evaluation/results/`; superseded results are in `superseded/`; console output of every run is in `logs/`.

| Run | Result file | Status | Note |
|---|---|---|---|
| `env` | `superseded/phase1f_env_20261222T133739.json` | superseded | OS shown as "Windows 10" (`platform.release()` is "10" on Windows 11), Docker field ambiguous, WSL missing. `environment()` fixed. An eval_v1 run was in progress (894 MB available). |
| `env` | `phase1f_env_20261222T135223.json` | kept | 214 MB available at start: other desktop programs held about 8 GB of commit. The concurrency memory guard was lowered to stop below 150 MB, and level 4 needs 300 MB; 300/600 MB would have stopped or skipped every level at this baseline. |
| `llm --device gpu --runs 5` | `phase1f_llm_gpu_20261222T135403.json` | kept | |
| `llm --device cpu --runs 3` | `phase1f_llm_cpu_20261222T135553.json` | kept | |
| `api --device gpu --runs 5 --concurrency 1,2,4` | `phase1f_api_gpu_20261222T135953.json` | kept | |
| `api --device cpu --runs 3 --concurrency 1,2,4` | `phase1f_api_cpu_20261222T140702.json` | kept | |
| `offline` (full, 1) | `superseded/phase1f_offline_20261222T141202.json` | superseded | 10/11 passed. F stopped on a harness JSONDecodeError, because the backend answered a plain-text 500. |
| `offline --only F` | `superseded/phase1f_offline_20261222T141356.json` | superseded | Harness TypeError in the reply summary (non-JSON body). |
| `offline --only F` | `superseded/phase1f_offline_20261222T141429.json` | superseded | Valid F result: FAIL. Every chat returned 500, `/api/kb/ask` returned 500, readiness said ok. |
| `offline` (full, 2) | `phase1f_offline_20261222T141825.json` | kept | 10/11 passed. F failed with the same defect. Guard self-test passed. |
| `offline --only F` (after the vector-store fix) | `phase1f_offline_20261222T152137.json` | kept | PASS. Chat 200 with the knowledge-base-unavailable reply, `/api/kb/ask` 503, readiness `degraded`. |
| `offline --only F2` (new scenario) | `phase1f_offline_20261222T152431.json` | kept | PASS. A real local Chroma server (`chroma run`, no Docker) stopped mid-session and restarted; also a backend started while it was down. Recovered without a restart in 10.1 s and 10.4 s. |

Harness changes between runs:
- environment detection (OS caption, Docker daemon, WSL);
- the application's retrieval parameters in `llm`;
- scenario G unloads the model just before its timed request;
- the memory-guard defaults;
- non-JSON response bodies are recorded instead of failing the run;
- a type-safe reply summary;
- the guard self-test;
- `--only`;
- scenario F2 and its local Chroma server (after the vector-store fix).

Note: `logs/*.log` stay on the local disk only: the repository's `*.log` ignore rule excludes them, and the result files above are the record.
