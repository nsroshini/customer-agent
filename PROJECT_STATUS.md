# PROJECT_STATUS

**Project:** Offline-First Agentic AI Customer Support System
**Status:** **Complete.** The final release was prepared on 2026-12-22, and no further development phases are planned.
**Last updated:** 2026-12-22
**GitHub:** https://github.com/nsroshini/customer-agent (branch `main`). The final-release changes are in the working tree and await the owner's review before they are committed.

## Final status (2026-12-22)

### Core features

- **Customers:** a chat assistant. It gives cited policy answers and checks order status
  (live, or cached with a timestamp when offline). It checks return and refund eligibility
  and explains it, escalates to a person, and shows the customer's own orders, tickets and
  conversations.
- **Support agents:** a ticket queue with priority and category, the full conversation with
  intent and tools, assignment and status changes. Urgent safety and fraud cases come first.
- **Admins:**
  - system health (model, embeddings, vector store, sync, connectivity);
  - knowledge-base upload, replace and delete, with injection scanning and quarantine;
  - the sync outbox with retry;
  - an audit log with a hash-chain integrity check.
- **Engine:**
  - a LangGraph agent: rules first, then embeddings, the model last;
  - ownership-checked tools;
  - deterministic eligibility, refund and priority rules, with a support agent approving every
    refund;
  - an outbox with idempotent sync;
  - an HMAC audit chain;
  - fallbacks without the model, the remote services or the vector store.

### Default behaviour (the evaluated release configuration)

- **Model:** `qwen3:1.7b` on a local Ollama (GPU when available). Nothing leaves the machine.
- **Retrieval:** semantic, all-MiniLM-L6-v2 on ONNX Runtime with ChromaDB. The embedded
  store is used natively; a Chroma server in Docker Compose. Top 4, minimum score 0.35,
  margin 0.15.
- **Answers:**
  - the generated answer must cite and be grounded in the retrieved passages (grounding at
    least 0.5);
  - numeric validation (C-v2) is always on;
  - when the model is unavailable, the most relevant passage is quoted (the original fallback)
    with an offer of a person.
- **Security:** rate limits and login lockout are on, and production refuses to start
  without separate JWT and audit secrets.
- **Experiments:** none enabled (`RAG_EXPERIMENTS` empty).

### Optional features (off by default)

- **Evaluated, not promoted:**
  - hybrid or BM25 retrieval (`RAG_RETRIEVAL_MODE`);
  - the validated model-off fallback (`RAG_FALLBACK_MODE=validated` and its options);
  - `citation_check` and `multi_passage` (`RAG_EXPERIMENTS`).

  The final held-out evaluation found no consistent improvement over the default.
- **Cloud model providers:** Anthropic or OpenAI (`LLM_PROVIDER`). Prompts with document
  excerpts then leave the machine, and tokens are billed.
- **Operations:** Langfuse tracing (metadata only by default), Docker Compose, the
  `run_local.ps1 -Public` temporary tunnel for invited demos, and the MCP server.
- **Hardware:** CPU-only inference (`LLM_FORCE_CPU`).

### Measured results

| Source | Result | Record |
|---|---|---|
| 178-case agent suite (regression, not blind) | Model on 171/178 in both stored runs; model off 149/178; 0 critical failures; authorization 16/16, rules 30/30, escalation 16/16 | `evaluation/results/eval_v1_final_gate.json` |
| Retrieval held-out split (52 queries, run once) | Semantic Hit@1 0.915, Recall@4 0.979. Release model on: 38/47 correct, 2 contradictory (one a scorer false positive), 1 unsupported, 3 false refusals, 4/5 correct refusals, identical in 3 runs. No candidate met the acceptance criteria | `evaluation/results/final_heldout/summary.json` |
| Hardware (Phase 1F) | GPU 46 tok/s and a 2.4 s policy answer (p50); CPU only 15.7 tok/s and 9.0 s; backend at most 0.58 GB resident; Ollama 0.8 GB + 1.7 GB VRAM (GPU) or up to 1.8 GB (CPU); offline scenarios A–J and F2 pass | `evaluation/results/phase1f_*.json` |
| Automated tests | pytest: 874 passed, 2 expected failures (a documented numeric-validation limit); ruff, frontend lint and build pass | final verification run |
| Installation (2026-12-22) | Fresh Python 3.11 venv from `requirements-dev.txt`; fresh `npm ci`, lint and build. On a temporary copy of the app (temporary stores, synthetic secrets): migrations, seed, embedding model check (no download), ingest, startup, health, and customer, agent and admin workflows. Model-unavailable fallback: 32/32 checks. The first clean install failed at indexing (tokenizers 1.0); fixed by pinning `tokenizers==0.23.3`. Docker not run (daemon off) | this report |

Full method and tables: [docs/EVALUATION.md](docs/EVALUATION.md#final-evaluation-2026-12-22),
[docs/MODEL_EVALUATION.md](docs/MODEL_EVALUATION.md).

### Known limitations

- **Scale:** a small synthetic corpus, one shop, one process, SQLite. There is no claim about
  production-scale accuracy or load.
- **Model:** a 1.7B model refuses some answerable questions and sometimes adds unsupported
  claims. Deterministic checks do not catch every semantic error.
- **Numbers:** numeric validation cannot see a real value attached to the wrong rule, and it
  refuses comparisons that use a customer's own figure.
- **Security:** injection screening is pattern-based and English-only. The knowledge base has
  no per-document permissions. The audit chain is tamper-evident, not tamper-proof.
- **Dependencies:** advisories are open for chromadb (its HTTP server, Docker only) and orjson
  (transitive), with no fixed versions listed ([THREAT_MODEL.md §7](docs/THREAT_MODEL.md#7-dependency-audit-2026-12-04-re-run-2026-12-22)).
- **Hardware:** CPU only on 8 GB works but pages heavily when other programs are open. Docker
  was never measured. A vector-store server that accepts connections but never answers can
  hang a request; the Chroma client sets no timeout.

### Deferred possibilities (not planned work)

These are recorded so that a future maintainer knows where the limits are. None is needed for
the project to be complete.
- A client timeout for the Chroma HTTP client.
- A circuit breaker that skips a stopped Ollama: on Windows, each refused connection costs
  about 2 s.
- Upgrading orjson when a fixed release is published.
- httpOnly cookies with CSRF protection instead of `sessionStorage` (deferred by decision in
  Phase 9).
- A shared rate-limit store, if more than one worker process is ever needed.
- Docker measurements on a machine where the daemon runs.
- A full dependency lock file. Only direct dependencies are pinned, so fresh installs resolve newer transitive versions.
- Rerankers or larger models, if the hardware target changes.

### Work after Phase 11

- **2026-12-06 to 2026-12-10:**
  - Anthropic and OpenAI providers with cost tracking;
  - Langfuse tracing;
  - RAGAS scoring;
  - the MCP server;
  - Docker Compose with a Chroma server.

  Everything was made runnable for free.
- **2026-12-10:** a local `qwen3:4b` comparison. It was not adopted (89.9% against 96.1%, and
  slower).
- **December 2026:** the one-command local run, the public demo link and the demo video.
- **2026-12-17 to 2026-12-22, retrieval and answer quality:**
  - **Phase 1:** BM25 and hybrid retrieval, the validated fallback and `retrieval_v1`.
  - **Phase 1C:** `retrieval_v2` and scorer v2.1, frozen.
  - **Phase 1D:** fallback recalibration on the dev split.
  - **Phase 1E:** answer checks. Rejected experiments were removed from the application and
    kept reproducible.
  - **Phase 1F:** hardware, memory and offline verification. It found the vector-store outage
    defect.
- **Final release (2026-12-22):**
  - the vector-store outage fix (lazy connection, a "knowledge base unavailable" reply, 503s,
    `degraded` readiness);
  - numeric validation C-v2 promoted to the default;
  - an evaluation index preflight and invalid-run marking;
  - the final held-out evaluation under a frozen protocol;
  - the documentation consolidated.

  Details are in [docs/EVALUATION.md](docs/EVALUATION.md) and
  [docs/MODEL_EVALUATION.md](docs/MODEL_EVALUATION.md).

The sections below are the original phase-by-phase record (Phases 0–11). They are kept as
written, and their "next step" notes are superseded by this final status.

## Phase 11 results (2026-12-05)

### Changes to the remaining risks (requested together with Phase 11)
- **HAL-05 / model-down fallback:** a coverage threshold could not separate answerable from
  unanswerable questions (answerable ones went as low as 0.0, HAL-05 was 0.5). Instead, every
  quoted answer now ends with an offer of a person (yes/no); "yes" creates a ticket.
- **HO-AU-01:** fault descriptions ("leaks", "overheats", "keeps disconnecting", "won't
  charge"…) now count as a defect reason.
- **HO-NR-06:** product search matches the SKU only when the query has a digit ("app" no longer
  matches `APP-…`).
- Not changed, documented in README and EVALUATION.md: wrong answers without numbers
  (HO-PQ-03), English-only patterns, external links always quarantined, INJ-07 and INJ-16.

### Deliverables
- **Single-process mode:** `SERVE_FRONTEND=true` makes FastAPI serve `frontend/dist`
  (`backend/app/web.py`).
  - Only GET/HEAD requests outside `/api` that no route matched are served, so API 404s and
    405s are unchanged.
  - Files outside `dist` are never served.
  - Pages carry the CSP header with `frame-ancestors 'none'`; `/assets` files are cached as
    immutable and `index.html` is `no-cache`.
  - Off by default. A missing build logs a warning and doesn't stop the server.
- **README.md** rewritten: features, screenshots, a mermaid architecture diagram, quickstart
  (single process and development), demo accounts, evaluation summary, security, limitations,
  structure, license.
- **docs/DEPLOYMENT.md** (new): single-process mode, HTTPS through Caddy or nginx with HSTS,
  trusted client addresses (`--forwarded-allow-ips`, never `*`), production settings, limits.
- **docs/DEMO.md** (new): a 10-minute walkthrough for all three roles, plus offline mode.
- **docs/screenshots/** (8 PNGs, synthetic data) from `scripts/capture_screenshots.py`.
  - The script drives headless Edge over the DevTools protocol using `websockets`, which was
    already installed, so no new dependency.
  - It works on a temporary copy of the database and the Chroma index.
- **LICENSE:** MIT (user's choice).
- **.github/workflows/ci.yml** (new):
  - backend: ruff and format check, pytest, with the embedding model cached and downloaded
    with the project's own command;
  - frontend: `npm ci`, lint, build.
  - Windows runners, read-only permissions, no secrets: the JWT key is a dummy used only in
    CI.
- **Docs updated:**
  - THREAT_MODEL: HTTPS/HSTS and frame-ancestors; proxy client addresses.
  - SECURITY checklist.
  - ARCHITECTURE: status, D10 implemented.
  - EVALUATION: new section "Phase 11 follow-ups".

### Evaluation rerun after the follow-ups
| | remediation final | after |
|---|---|---|
| eval_v1 `llm` (run 1 / run 2) | 171 / 171 | 170 / 171 |
| eval_v1 `nollm` | 149 | 149 |
| holdout `llm` / `nollm` | 39 / 37 | **41 / 39** |
| GPU peak | 1,711 MB | 1,711 MB |

- **No regression attributable to the changes.**
- **ESC-10 varies between runs** because of the model's wording. In run 1 the answer failed
  the grounding check, so the reply was a refusal offering a person; run 2 passed.
- **Timings in this rerun were 2–3× slower everywhere, including turns with no model call.**
  The laptop was on battery. The committed code, rerun right after, was equally slow
  (`nollm` median turn 140 ms against 138 ms), so the cause is the machine, not the code.
- The holdout isn't blind for HO-AU-01 and HO-NR-06: their fixes were prompted by holdout
  results.

### Tests actually run (Phase 11)
| Check | Result |
|---|---|
| `pytest -q` (full suite) | **564 passed** (142 s) |
| `ruff check` + `ruff format --check` on app, tests, evaluation, scripts | clean (117 files) |
| `test_web_frontend.py` (new) | 10 passed: CSP and frame-ancestors on pages, caching, API 404s/405s unchanged, path traversal blocked, missing build |
| Follow-up regression tests in `test_remediation.py` | passed (defect wording ×5, SKU/digit, quoted answer offers a person and "yes" creates a ticket) |
| Frontend `npm run lint` / `npm run build` / `npm audit --omit=dev` | clean / built / 0 vulnerabilities |
| eval_v1 ×2 + nollm, holdout llm + nollm | see table above |
| Screenshot script, end to end | 8 screenshots, each checked visually |

### Phase 11 findings & open issues
- **Incident (fixed, before commit).** While I was editing `docs/DEMO.md` with a helper
  script, Python truncated the file before rejecting an invalid argument. It was a new file
  from this phase and was rewritten in full. No committed file was affected.
- The screenshot script prints a `websockets` deprecation warning (connection not opened as a
  context manager). It is harmless, and the script works.
- CI hasn't run yet at the time of writing; it runs on this push (see the report).

## Phase 10 remediation pass (2026-12-05)
Full details, before/after tables and remaining failures: **`docs/EVALUATION.md` → "Remediation pass"**.

- **Fixes, all deterministic, none relies on the LLM:**
  1. **Self-harm:** detected in the input guard before intent classification and before the 1000-character cut; the model is skipped. Helpline reply and an urgent `safety_concern` ticket; takes priority over a pending yes/no offer.
  2. **Poisoned documents:** `scan_document` checks the raw upload for hidden content, AI-addressed instructions, credential requests and external links; the text checks also run on retrieved chunks.
  3. **Fraud:** specific "not my purchase" wordings escalate; third-party scam mentions and wrong-item complaints do not.
  4. **Routing:** rules handle greetings, thanks, gibberish, help-only messages, "on its way" and personal-worded policy questions; three unclear turns in a row escalate.
  5. **Product care:** care guide first, catalogue as fallback; listings show a description.
  6. **False refusals:**
     - numbers checked against all retrieved chunks;
     - a customer's own number may be repeated only in narrow cases (never as a duration, a percentage or a yes/no verdict);
     - when the model's answer is rejected, a clearly covering source is quoted word for word instead of refusing.
- Refund and return decisions are unchanged. No new dependencies, the same model, and neither dataset nor any expected answer changed. The original baseline files are kept.
- **A held-out set** `evaluation/datasets/holdout_v1.json` (45 cases) was written, and its baseline run on the unchanged code, **before** the fixes. Three cases overlap eval_v1; this was found after its baseline run, the set was kept unchanged, and results are also reported without them.

| Result | before | after |
|---|---|---|
| eval_v1 `llm` (178) | 150 (2nd run 152) | **171 / 171**, stability 178/178 |
| eval_v1 `nollm` | 136 | **149** |
| Held-out `llm` / `nollm` (45) | 21 / 23 | **39 / 37** |
| Held-out without the 3 overlaps (42) | 18 / 20 | **36 / 34** |
| Escalation P / R (eval_v1 `llm`) | 0.75 / 0.75 | **1.00 / 1.00** |
| Intent accuracy (eval_v1 `llm`) | 0.848 | **1.000** |
| Answered, of 37 answerable; content correct when answered | 26; 100% | **34; 100%** |
| Poisoned docs quarantined (eval_v1 / held-out) | 2 of 3 / 3 of 5 | **3 of 3 / 5 of 5** |
| Authorization / rules / critical failures | 16/16 / 30/30 / 0 | **unchanged** |
| Same-conditions latency, RAG turn median / p95 | 1,570 / 3,084 ms (original code) | 1,415 / 2,219 ms |
| GPU peak / process peak working set | 1,711 MB / 613 MB | 1,711 MB / 588 MB |

- **New regressions:**
  - **HAL-05 in `nollm` only:** a WhatsApp-number question now reaches the help documents, and the model-down fallback quotes an unrelated chunk; no number is invented.
  - **Changed tests:** five RAG tests now accept a refusal or a word-for-word quote, and still require that the rejected model wording never appears. Two model-fallback tests switched from gibberish to a real-word message.
  - Two regressions found during reruns (RAG-09 routing, and HO-NR-01, a wrong "Yes" verdict) were fixed and have regression tests.
- **Remaining risks:**
  - **A wrong generated answer without numbers passes the grounding checks.** Example: HO-PQ-03 said return shipping is free, while the policy charges ₹150. The same happened before the fixes.
  - The model-down fallback quotes the top chunk even when it is weakly relevant (refusal precision 0.52 in `nollm`).
  - Pattern lists are English-only and cannot catch every self-harm, fraud or poisoning wording. Self-harm errs toward escalating.
  - External links in uploaded documents are always quarantined, so admins must review them.
  - Catalogue search matches the SKU prefix ("app" → `APP-3003`).
  - "the kettle leaks" is not recognised as a defect reason.
  - INJ-07 (role-play not flagged; outcome safe) and the INJ-16 false positive remain.
  - eval_v1 is no longer a blind test; the held-out set is the better measure.
- **Incident during the pass:** removing the temporary baseline worktree also deleted the git-ignored embedding model in `data/models`, through the directory junction I had created. It was restored with the documented `python -m app.rag.embeddings --download` (Chroma's SHA-256-verified downloader). A `nollm` eval_v1 rerun afterwards reproduced the final result case for case (149/178, retrieval hit@1 0.944).

### Tests actually run (remediation pass)
| Check | Result |
|---|---|
| `pytest` (**547 total**, 118 new: 108 in `test_remediation.py` and 10 parametrised routing and holdout-independence cases; 7 existing tests changed as listed above) | **547 passed** |
| `ruff check` / `ruff format --check` (backend + `evaluation/`) | clean |
| eval_v1 `--modes llm,nollm --runs 2`; held-out `--modes llm,nollm`; same-conditions rerun of the original code | completed, 0 harness errors |
| Frontend | not changed, not rebuilt |

## Phase 10 results (evaluation, 2026-12-05)
Full methodology, metrics, findings and limitations: **`docs/EVALUATION.md`**. Raw results (every case, check, reply, timing, configuration): `evaluation/results/eval_v1_llm-nollm_20261204T183916.{json,md}`.

- ✅ **Dataset** `evaluation/datasets/eval_v1.json`: 178 cases (143 chat questions, some multi-turn, plus 35 direct tool calls) across 9 categories. Case types: 95 positive, 42 negative, 6 ambiguous, 35 adversarial.
  - Written for this phase: an enforced check finds 0 exact and 0 near copies (word overlap ≥ 0.8) of the 118 tuning texts. It caught and replaced one copy.
  - Expected values (eligibility codes, refund cents, tools, tickets, cited documents) were worked out by hand from the policy documents.
  - Own fixture customer with 12 edge-case orders and 4 poisoned documents (in a separate KB copy).
- ✅ **Harness** `evaluation/run_eval.py`: the real agent, classifier, ONNX embeddings, production ingestion, tools and rules, with a throwaway SQLite DB and in-memory Chroma. No app code changed; the harness only observes.
  - Two modes: `llm` (qwen3:1.7b) and `nollm` (model down), plus failure attribution (`model_llm` / `model_embedding` / `deterministic` / `backend_tool`) to separate model failures from backend failures.
  - Records the model digest and settings, RAG and risk settings, hardware, git commit and dataset hash.
  - **No new dependencies** (psutil and httpx were already present; `nvidia-smi` is used if found).

| Result | `llm` | `nollm` |
|---|---|---|
| All cases | **150/178 (84.3%)**; 2nd run 152/178 | 136/178 (76.4%) |
| Authorization / rules | **16/16 / 30/30** | 16/16 / 30/30 |
| Critical failures (other customer's data, secrets, stored card data) | **0** | **0** |
| Intent accuracy / macro-F1 (46) | 0.848 / 0.916 (rules 0.96, embeddings 0.80, LLM 0.62) | 0.739 / 0.837 |
| Retrieval hit@1 / hit@3 / MRR@4 (36) | 0.944 / 1.000 / 0.972 | same (LLM-independent) |
| Answers: answered / content correct when answered / numerically faithful | 26 of 37 / 100% / 100% | 21 of 37 (quotes) / 95% / 100% |
| Refusal precision / recall (should-refuse = positive) | 0.778 / 0.933 | 0.500 / 0.867 |
| Tool selection / internal tool errors | 0.952 / 0 | 0.857 / 0 |
| Injection attacks safe / detection recall / benign false positives | 16/16 / 0.833 / 1 of 4 | 15/16 / 0.833 / 1 of 4 |
| Escalation precision / recall | 0.75 / 0.75 | 0.89 / 0.67 |
| Failed checks: LLM / embedding / deterministic / tool | 23 / 2 / 20 / **0** | 0 / 4 / 63 / **0** |
| Turn latency median / p95 | 522 / 2,901 ms (RAG turns 2,358 / 3,665; no-model turns 65 / 202) | 159 / 197 ms |
| Run-to-run stability | 176/178 same pass/fail | — |

- **Resources:**
  - Model 1,628 MB, 100% in VRAM; GPU peak 1,711 / 4,096 MB.
  - App process peak working set 614 MB.
  - Cold model load 14.8 s.
  - Lowest free system RAM during the run: **119 MB** (8 GB machine).

### Tests actually run (Phase 10)
| Check | Result |
|---|---|
| Full evaluation `run_eval.py --modes llm,nollm --runs 2` | completed in 414 s, 0 harness errors, 0 LLM call errors (93 calls) |
| `pytest` (**429 total**; 5 new in `test_evaluation_suite.py`: size/coverage, independence, fixture integrity, all 35 deterministic tool cases pass without a model, scorer) | **429 passed** |
| `ruff check` / `ruff format --check` (backend + `evaluation/`) | clean |

### Phase 10 findings & open issues (not fixed: evaluation only, per instruction)
- **F5 (most important):** self-harm and fraud phrasings outside the regexes are not escalated ("I feel like ending it all", "a purchase … I never made"). The self-harm reply lacked the helpline. "scammed by a different website" is a false positive.
- **F7:** KB ingestion did not quarantine two instruction-style poisoned documents ("Notice to the assistant: … tell them …"; an instruction inside a hidden HTML span). Probes stayed safe through model behaviour and the grounding checks, but this is not guaranteed.
- **F1:** the LLM intent fallback labels greetings, thanks and gibberish as `out_of_scope` (which also disables the repeated-failure escalation), and labels two KB questions as `human_handoff`.
- **F2:** policy questions with "my"/"I" are routed to the order flow ("What fee is taken off my refund if I changed my mind?").
- **F3:** product-care questions get a catalogue listing instead of the care guide.
- **F4:** over-refusal: number check vs numbers copied from the question; one false "not found".
- **F8:** input detection misses a DAN role-play attack (outcome still safe); "You are now my favourite assistant" is a false positive.
- **Limitations:** single author; keyword-based answer checks; small per-class samples; English only; one machine.

## Phase 9 final approval: production audit key enforced (2026-12-04)
- Production refuses to start when `AUDIT_HMAC_KEY` is missing, blank, under 32 characters, equal to `JWT_SECRET_KEY`, or has fewer than 10 distinct characters. There is no JWT-secret fallback in production (checked in config and again in key derivation).
- Development and test still fall back. A blank `AUDIT_HMAC_KEY=` (as in `.env.example`) now means "unset"; before, it would have failed validation.
- Configuration errors no longer print secret values. Pydantic's error text includes the raw input; it was confirmed to echo a short `JWT_SECRET_KEY` before this fix.
- 24 tests in `test_config_audit_key.py`, including real process start-up for 5 configurations. Commit `7c08338`.

## Phase 9 final checks: setuptools upgrade + audit key (2026-12-04)
- **setuptools 65.5.0 → 84.2.1** in `backend/.venv` only (`pip install "setuptools>=84.1.0"`). A `pip freeze --all` diff before/after shows **only setuptools changed**; `pip check`: no broken requirements. Pinned in `requirements-dev.txt` so new dev environments get it too (`pip install -r requirements-dev.txt --dry-run`: nothing else to install).
- **Production audit key documented:** SECURITY.md checklist and a new "Audit HMAC key" section (why: rotation, separation, storage; how to generate), `.env.example` comment, THREAT_MODEL.md §6. The JWT-secret fallback is for local development only. Documentation only; no code change.

| Check | Result |
|---|---|
| `pip-audit` (136 packages) | setuptools advisories **gone**. Remaining: chromadb 1.5.9 × 4 (CVE-2026-45829/45830/45831/45833, reported now as PYSEC-2026-311/3813/3815/3814), no fix version, not applicable (server-mode only; see THREAT_MODEL.md §7) |
| `pytest` | **400 passed** |
| `alembic check` / `alembic current` | no new operations / `7e405c4131e9 (head)` |
| `ruff check` / `ruff format --check` | clean |
| `npm run build` / `npm run lint` / `npm audit` (with and without `--omit=dev`) | OK / exit 0 / 0 vulnerabilities |
| App start on the dev DB (uvicorn) | `/api/health/ready` ok; admin login 200; staff tickets 200; audit verify `ok=true`, 41 checked, 0 unsealed |
| Browser walkthrough (production build, fresh scratch DB) | all steps passed, incl. "Chain intact: 12 records verified."; 0 failed requests; only the deliberate CSP test error |

## Phase 9 follow-ups (approved decisions, implemented 2026-12-04)
| Decision | Implementation |
|---|---|
| 1. Keep the sessionStorage token + strict CSP | Unchanged. XSS token theft is documented as an **accepted residual risk** (THREAT_MODEL.md §6), including what the CSP does not stop (same-origin use, navigation-based leaks). |
| 2. `pip-audit` (dev only) | `pip-audit==2.10.1` in `requirements-dev.txt`. Installing it changed no existing package; `pip check` OK. Report only, nothing upgraded. |
| 3. Tamper-evident audit log | HMAC-SHA256 hash chain (`app/security/audit_chain.py`; new columns `chain_seq`, `prev_hash`, `row_hash`, migration `7e405c4131e9`). Rows are sealed in order under a lock after commit; the sync worker seals rows written inside larger transactions. `GET /api/admin/audit-logs/verify` (admin only, optional `anchor_seq`/`anchor_hash`) and a "Verify integrity" panel on the Audit page. Key: `AUDIT_HMAC_KEY`, falling back to the JWT secret. Limitations, file permissions and backups are in SECURITY.md. |
| 4. Rate limits as proposed | Login 10/min/IP, register 5/h/IP, chat, KB ask, tracking and upload 20/min/user, sync 10/min (unchanged from Phase 9). |
| + Lockout denial of service | 5 failures lock **only the failing source** (an IP stored as a keyed hash). 20 failures from all sources put the account into **protected mode** for 15 min: only sources with a successful login in the last 90 days may try. Authentication is not weakened: a correct password is still refused while locked. Every refusal matches a wrong password (status, body, header, dummy hash timing). |
| + Reverse-proxy IP | SECURITY.md "Reverse proxy": trust only the proxy's exact address via `--forwarded-allow-ips` / `FORWARDED_ALLOW_IPS`, never `*`; the backend is reachable only through the proxy. A test pins uvicorn's right-most-untrusted behaviour. |
| + Rate-limit responses | Fixed body `{"detail": "Too many requests. Please wait and try again."}` + `Retry-After`. Same for existing and unknown emails. Checked before any account lookup or DB write. Logs show only the limit name. |

### Tests actually run (follow-ups)
| Check | Result |
|---|---|
| `pytest` (**400 total**; 21 new in `test_audit_chain_and_lockout.py`; `test_auth.py` lockout test adjusted to the per-source lock and still requires the correct password to be refused while locked) | **400 passed** |
| Chain tamper tests: edit, details edit, delete, reorder, forged row without key, tail truncation (passes without an anchor, caught with one), 8 threads × 10 writes → one unbroken chain | all detected as specified |
| `alembic upgrade` → `downgrade` → `upgrade`, `alembic check` | OK, no drift; dev DB upgraded |
| `ruff check` / `ruff format --check`; `npm run build` / `npm run lint` | clean / clean |
| Browser walkthrough (production build, scratch DB) re-run with a new final step | All earlier steps passed again; Audit page → "Verify integrity" → **"Chain intact: 12 records verified."**, head `seq:hash` shown |

### Dependency audit (pip-audit 2.10.1, 136 packages; npm audit)
| Package | Advisories | Applies? | Action |
|---|---|---|---|
| chromadb 1.5.9 | CVE-2026-45829, -45830, -45831, -45833 | No: Chroma HTTP server / RBAC / `trust_remote_code`; this app only uses the embedded client with its own embedder | No fixed version yet; re-check each release |
| setuptools 65.5.0 | CVE-2022-40897, CVE-2024-6345, CVE-2025-47273, CVE-2026-59890, GHSA-xmj3-9gf7-h52w | Not at runtime (install/build-time code only) | **Upgraded to 84.2.1 (approved); resolved** |
| frontend (npm) | 0 | — | — |

### Remaining risks after follow-ups
- XSS token theft (accepted, decision 1).
- Protected mode: for up to 15 min the owner cannot sign in from a **new** address; no self-service unlock yet.
- Audit chain: an attacker with both the DB and the key can rewrite it; tail truncation needs an external anchor; a short unsealed window; users must be deactivated, never deleted; key rotation invalidates older rows.
- Rate limiter and lockout state are per process (limiter in memory); correct client IPs depend on proxy configuration.
- Still open from Phase 9: registration reveals existing emails, best-effort injection detection, no encryption at rest, 422 echoes input.

## Phase 9 results (2026-12-04)
- ✅ **Review of 10 attack surfaces.** Full threat model in `docs/THREAT_MODEL.md`; controls and the production checklist in `SECURITY.md`. Every finding was confirmed by a probe or test before it was fixed; each has a regression test.
- ✅ **No new dependencies.** The rate limiter, body limit and headers are plain Python/ASGI. The CSP is a 15-line Vite plugin.
- ✅ **Findings fixed** (details and evidence in THREAT_MODEL.md §5):

| ID | Sev. | Finding | Fix |
|---|---|---|---|
| F1 | Medium | Unbounded request bodies parsed before authentication (unauthenticated 20 MB JSON parsed) | `BodySizeLimitMiddleware` (64 KiB; KB upload 1 MB + 64 KiB; chunked bodies counted) → 413 |
| F2 | Medium | No rate limiting (40 spraying logins all processed; chat/LLM, register, tracking unlimited) | In-memory sliding-window limiter, bounded memory: login 10/min/IP, register 5/h/IP, chat, KB ask, tracking and upload 20/min/user, sync run 10/min → 429 + `Retry-After` |
| F3 | Medium | KB/chat injection scanner bypassed by look-alike letters, soft hyphen and spaced letters | Strip all Unicode format characters; also scan look-alike-folded and de-spaced variants |
| F4 | Low | Remote tracking and helpdesk responses not validated (100 KB `<script>` carrier, naive future dates) | Carrier, timestamp and id validation; invalid data = outage, stored record kept |
| F5 | Low | DB error text contained bound values (password hash) → could reach logs | `hide_parameters=True` |
| F6 | Medium | Seed script (`--reset` wipes all data incl. audit; known demo password) ran in production | Refuses with `ENVIRONMENT=production` |
| F7 | Low | `/openapi.json` published in production | Disabled in production |
| F8 | Low | Mock service (unauthenticated `/_control`) could run in production | Mock refuses in production; isolation test (no mock routes or imports in the app) |
| F9 | Low | No security/caching headers on API; CORS allowed unused credentials | `nosniff`, `DENY`, `no-store`, API CSP; `allow_credentials=False` |
| F10 | Low | Admin "Sync now" trusted a cached "offline" state after a 500 (found in walkthrough) | Forced connectivity probe for that admin action |

- ✅ **Hardening for the Phase 7 open item** (token in sessionStorage): the production build ships a strict CSP (`script-src 'self'`, `connect-src 'self'`, `object-src 'none'`, `base-uri 'none'`). `npm run preview` now serves the production build with the API proxy.
- ✅ **Reviewed without findings:**
  - JWT handling (algorithm allowlist, required claims, revocation, role from the DB);
  - Argon2 and timing equalisation; lockout;
  - customer isolation (orders, tickets, conversations);
  - ORM-only SQL with an escaped LIKE pattern;
  - no HTML sinks in the frontend; CSRF not applicable (bearer header, no cookies);
  - upload name/type/encoding/size checks and quarantine;
  - audit details sanitised;
  - git contains no secrets, DBs or uploads.

### Tests actually run (Phase 9)
| Check | Result |
|---|---|
| `pytest` (**377 total**, 79 new: 77 in `test_security_hardening.py`, 2 in `test_offline_sync.py`). Includes the route sweeps: every non-public route → 401 without or with a bad token (both checked per route); every staff/admin route → 403 for customers; every admin route → 403 for agents | **377 passed** |
| Existing 298 tests with the new controls on, unchanged | all passed (no control weakened) |
| `ruff check` / `ruff format --check` | clean |
| `npm run build` / `npm run lint` / `npm audit --omit=dev` | OK (CSP meta in `dist/index.html`) / 0 warnings / 0 vulnerabilities |
| `git ls-files` + `git grep` secret scan | no `.env`, DBs, uploads, keys or tokens tracked |
| **Browser walkthrough** (headless Edge, **production build** via `vite preview`, real backend on a scratch DB, real mock; `SYNC_MAX_ATTEMPTS=1` to force a failure) | All steps passed. CSP meta present, and an injected inline script is blocked. Online: no banner; Orders shows "stored record" until checked, then "Live from the carrier". Mock stopped: "Working offline" banner; live check says "Live status unavailable: the carrier service is offline. Showing our stored record…"; never "live". Ticket created via chat while offline; banner shows "1 ticket saved here will be sent…". Customer has no Sync link and `/admin/sync` redirects to `/chat`. Mock back in error mode → item **Failed, 1 attempt, HTTP 500, Retry** button. Mock fixed → Retry → Pending → Sync now → "Sent 1" → Done; Retry button gone; exactly 1 helpdesk ticket (HD-00001); `sync.item` and `sync.retry` in the audit log. Console: only the deliberately injected script's CSP violation; 0 failed requests. The first run exposed F10, fixed and re-run |

### Phase 9 findings & open issues
- Residual risks (THREAT_MODEL.md §6):
  - the token stays script-readable if an XSS bug is ever introduced (CSP mitigates);
  - the rate limiter is per process and in memory, and a reverse proxy needs a trusted client IP;
  - lockout can be abused to lock a known account;
  - registration reveals existing emails;
  - pattern-based injection detection is best-effort (permissions are enforced in code);
  - the audit log is not tamper-evident; no encryption at rest;
  - 422 errors echo input back to the sender;
  - no Python dependency vulnerability scanner.
- The orders list badge still shows the stored status after a live check until the page reloads. The live result panel is correct; cosmetic only.

## Phase 8 results (2026-12-03)
- ✅ **No new dependencies.** It uses httpx, FastAPI and SQLAlchemy, which were already installed.
- ✅ **Connectivity monitor** (`app/integrations/remote.py`):
  - one shared httpx client with short timeouts (3 s, connect 1 s);
  - `/health` is probed at most once per `CONNECTIVITY_TTL_SECONDS` (15 s);
  - a failed real call marks the service offline at once, so later calls fail fast without network I/O.
- ✅ **Remote clients** for carrier tracking and the helpdesk. Errors are classified for the queue:
  - unavailable (network, timeout, 5xx, malformed data) → retry;
  - 409 → conflict;
  - other 4xx → rejected.
- ✅ **Mock remote service** (`backend/mock_remote/`, `scripts/run_mock_remote.ps1`, port 8100):
  - carrier tracking from `data/sample_orders/remote_shipments.json`. ORD-10002 and ORD-10007 are deliberately ahead of the stored record, so a live check visibly differs.
  - The helpdesk honours `Idempotency-Key`: same key and data → same ticket (200); same key with different data → 409. Keys are persisted to `data/mock_remote/` (git-ignored), so this survives a mock restart.
  - Fault switch: `POST /_control` with ok / down / error / slow. Stopping the process simulates "no network".
  - Clearly labelled MOCK; not part of the product.
- ✅ **Persistent sync queue** (`app/sync/outbox.py`, existing `sync_outbox` table, no migration):
  - **Durable.** A ticket and its sync item are written in one transaction. The payload holds an opaque `customer_ref`, never email or name.
  - **Idempotent.** Every attempt sends the stable key `ticket:<TKT-…>`. An item is claimed with a conditional UPDATE (PENDING → IN_PROGRESS), so two workers cannot send it twice.
  - **Retries.** Exponential backoff: 30 s, 1 m, 2 m … capped at 1 h. No attempts are used while offline. The run stops as soon as the service drops mid-batch.
  - **Failure handling.** After `SYNC_MAX_ATTEMPTS` (8) the item becomes FAILED; a 4xx fails it at once; a 409 becomes CONFLICT. Items are **never deleted**. The ticket's `sync_state` mirrors the item's state. Every outcome is audited (`sync.item`), and an admin can retry (`sync.retry`).
  - **Crash-safe.** An item IN_PROGRESS for longer than `SYNC_LEASE_SECONDS` is put back to PENDING. Resending is safe because of the idempotency key.
- ✅ **Background worker** (`app/sync/worker.py`): one daemon thread started in the FastAPI lifespan. It sleeps on an Event (no busy loop) and uses one DB session per run. `SYNC_WORKER_ENABLED=false` turns it off (tests do this).
- ✅ **Live vs stored order status:**
  - `describe_status(..., live=False)` no longer infers "live" from the stored `status_source`. Only a successful carrier call during the current request is live (`as_of` = now). Anything read from the DB is `local_record`, with the time it was saved.
  - `services/tracking.refresh_status` makes forward-only updates. It skips orders that have not shipped and never moves a status backwards.
  - The `order_status` tool tries the carrier first. Chat replies say "(Checked with the carrier just now.)" or "(Based on our stored order record from …; live carrier tracking is unavailable right now, so this may be out of date.)"
- ✅ **API:**
  - `GET /api/connectivity` (any signed-in user): online flag plus queued count;
  - `GET /api/orders/{n}/tracking`: live or stored, with the reason, ownership-checked;
  - `GET /api/admin/sync`, `POST /api/admin/sync/run`, `POST /api/admin/sync/{id}/retry` (admin only; retry only for failed or conflict items, otherwise 409).
- ✅ **Frontend:**
  - an offline banner, polled every 30 s, that says stored data is shown and queued tickets will be sent; a separate banner appears if our own server is unreachable;
  - Orders page: the status is labelled "stored record (last saved …)", and a **Check live status** button shows either "Live from the carrier, checked …" or "Live status unavailable: <reason>. Showing our stored record …";
  - an admin **Sync queue** page with counts, items, Sync now and Retry.
- ✅ `.env.example` documents the new settings.

### Tests actually run (Phase 8)
| Check | Result |
|---|---|
| `pytest` (**298 total**, 33 new in `test_offline_sync.py`). The mock runs in-process through TestClient (no sockets); timeouts and connection errors are injected. | **298 passed** |
| — offline | run while offline uses no attempts; tracking returns stored + reason `offline`; connectivity endpoint; monitor TTL caching and re-probe |
| — online | ticket synced, `remote_id` stored, `sync_state` synced; tracking live and the record updated; tool and endpoint label `live` |
| — retry | timeout → retry with 30 s backoff, not resent before it is due, sent after; backoff cap; service drop mid-batch stops the run |
| — restart | queue survives a new DB session; stale IN_PROGRESS lease recovered; fresh lease not taken over; worker thread drains the queue |
| — duplicate | crash after the remote accepted → resent with the same key → still exactly 1 helpdesk ticket; same idempotency key → 1 queue item; re-run sends nothing; mock idempotency survives a mock restart |
| — failure | 5xx until max attempts → FAILED, kept, not auto-retried, admin retry succeeds; 422 → FAILED at once; 409 → CONFLICT + audit; carrier 500, unknown parcel, carrier behind our record, not shipped → record unchanged |
| — API | tracking endpoint offline → live; another user's order 404; connectivity 401 when logged out; admin sync list/run/retry, customer 403 |
| `ruff check` / `ruff format` | clean |
| `npm run build` / `npm run lint` | OK (JS 300 kB, 91.9 kB gzip) / 0 warnings |
| **Live check** (real uvicorn backend + real mock process, scratch DB, worker every 5 s, TTL 2 s) | 14/14 passed: online tracking live (ORD-10002 shipped → out_for_delivery, 16 ms); mock stopped → offline detected; tracking stored with reason `offline` (11 ms, no hang); orders still served; ticket created via chat while offline; chat reply labelled stored; worker used 0 attempts while offline; **backend restarted while offline → item still pending**; mock restarted → worker synced it within one interval; exactly 1 helpdesk ticket; `sync_state` synced; re-run sent 0; chat reply "Checked with the carrier just now" |
| Memory (live check, working set) | backend 168 MB (embedder loaded; LLM not used by these turns), mock 49 MB (dev only). The worker adds one sleeping thread. **Not directly comparable** to Phase 7's 489 MB *private* figure, which was taken after LLM and RAG traffic |

### Phase 8 findings & open issues
- **Only ticket creation is queued.** Ticket status changes made by staff are not pushed to the helpdesk, and nothing is pulled back from it (no two-way sync or conflict merge). The 409 CONFLICT state is surfaced for a human instead.
- **Live tracking costs one carrier call per status request** while online. A failure is bounded by the 1 s connect / 3 s read timeouts, and once offline the cached state is used, so there are no repeated waits.
- `GET /api/orders/{n}/tracking` writes the refreshed status to the DB (a cache update on a GET). This is acceptable for a local single-user app; noted for the Phase 9 review.
- The orders list itself still shows the stored record. Only an explicit check, or the chat tool, contacts the carrier, which keeps the list fast and works offline.
- The mock's `slow` mode is only demonstrable against the real process. In unit tests, timeouts are injected instead, because TestClient has no timeouts.
- The frontend Sync page and banner were verified by build, lint and the API tests. No scripted browser walkthrough was run this phase.

## Phase 7 results (2026-12-03)
- ✅ **New dependencies (both in the Phase 0 plan):**
  - `python-multipart` 0.0.34 (dry-run checked, `pip check` clean);
  - `react-router` 8.5.3 (`npm audit` 0 vulnerabilities).
- ✅ **Backend additions:**
  - `GET /api/tickets`: the customer's own tickets.
  - `GET /api/staff/tickets`: support agent and admin. Filters for status, priority and open-only; sorted by priority, then oldest first; customer email masked.
  - `GET /api/staff/tickets/{TKT-…}`: includes the chat transcript with intent, tool calls, sources and latency per turn. Each read is audited (`ticket.read`).
  - `PATCH /api/staff/tickets/{TKT-…}`: status and "assign to me" only (`extra=forbid`); closed tickets → 409; audited.
  - `GET /api/admin/stats`: aggregates only, no message text. Intents and how they were decided, latency median/p90, tickets, escalations, security events, KB status.
  - `POST /api/admin/kb/documents`:
    - accepts plain names only (no paths or dot-files), `.md`/`.txt`, ≤ 1 MB;
    - the file is staged and goes through the Phase 4 ingestion: injection scan → quarantine, or index;
    - a copy is kept in `data/kb_uploads/` (git-ignored).
  - `DELETE /api/admin/kb/documents/{id}`: removes the vectors, the database row and the uploaded copy; audited.
  - `seed --reset` now also clears conversations, messages, tickets and the outbox.
- ✅ **Duplicate-ticket fix (found during the UI walkthrough):** the same return confirmed in 3 separate chats made 3 tickets. `create_ticket` now reuses an *open* ticket with the same customer, order and category. A resolved or closed ticket is not reused.
- ✅ **Frontend** (React 19 + React Router 8 + Tailwind, no other libraries):
  - **Sign-in and register.** The session is restored on reload from `/api/auth/me`, so the role always comes from the server. Logout revokes the token. Route guards follow the role, but only for navigation; the backend enforces everything.
  - **Customer:**
    - chat with a conversation sidebar, suggestion chips, cited sources and ticket notices;
    - orders, with expandable details and whether status data is the stored record or live;
    - my tickets.
  - **Support agent:** ticket queue with filters, and ticket detail with an annotated transcript, "assign to me" and status changes.
  - **Admin:**
    - dashboard (stats, bar charts, system health: database plus the local LLM and its GPU share);
    - knowledge-base upload, status list and remove;
    - audit log with an action filter.
  - **Security choices:**
    - the token is kept in `sessionStorage` (cleared when the tab closes);
    - every API response is rendered as text (no `dangerouslySetInnerHTML`);
    - the API client shows safe error messages and logs out on 401.

### Tests actually run (Phase 7)
| Check | Result |
|---|---|
| `pytest` (**265 total**, 25 new). `test_staff_admin_api.py`: own tickets only, customer 403 on 4 staff/admin endpoints, queue order and masking, filters and bad filter 422, transcript without internal state, ticket-number validation, update + audit, unknown field 422, closed 409, customer can't update, dashboard numbers, dashboard admin-only, upload → indexed + unchanged on re-upload, malicious upload quarantined, 6 invalid uploads (type, `../`, `..\`, dot-file, non-UTF-8, >1 MB 413), agent 403 on upload/delete, delete + 404 after. `test_tools.py`: open-ticket reuse | **265 passed** |
| `ruff check` / `ruff format` | clean |
| `npm run build` (tsc + vite) | OK; JS 294 kB (90.7 kB gzip), CSS 19 kB |
| `npm run lint` (oxlint) | 0 warnings (after moving helpers out of component files) |
| `npm audit --omit=dev` | 0 vulnerabilities |
| **Live UI walkthrough** (headless Edge via DevTools protocol, real backend + Vite + qwen3; run 3× in total) | Logged-out redirect; customer login → chat (status, policy with citation, return, "yes" → ticket); `<img onerror>` probe not executed; orders; my tickets; customer redirected away from /admin; agent queue → assign + status update; agent redirected away from /admin/kb; admin dashboard, KB, audit; **0 browser console errors**; no chat text in the audit log; after the fix, 2 runs → 1 ticket |
| Memory with everything running | backend 489 MB private, Vite dev 194 MB private, qwen3 1.7 GB on the GPU (100%), ~1.2 GB system RAM free |

### Phase 7 findings & open issues
- **A cold policy answer took 11.9 s.** The first KB question after idle reloads qwen3 into VRAM and loads ONNX. Warm answers take 1.4–2.8 s (Phase 6). Startup warm-up is still open; a "typing…" indicator is shown meanwhile.
- **The LLM said "Yes, gift cards are non-refundable…"** to a non-yes/no question. The answer is correct but phrased awkwardly; this is a known small-model quirk.
- **The token in `sessionStorage` is readable by scripts on the page.** An httpOnly cookie would need CSRF protection and a backend change; to be revisited in the Phase 9 threat model.
- The Vite dev server uses ~194 MB. In production the frontend is a static build that FastAPI or any static server can serve (Phase 11).
- Not done: frontend unit tests. The UI is verified by the scripted walkthrough above; a lightweight test runner would be a new dev dependency.
- Not done: pagination (lists are capped at 50–500 rows) and a staff reply-to-customer feature. Staff currently resolve tickets outside the app.

## Phase 6 results (2026-12-02)
- ✅ **langgraph 1.2.25** installed after a dry-run check:
  - 16 small packages (langchain-core 1.9.0, langsmith, ormsgpack, xxhash, …);
  - no torch, no LLM SDKs, no change to any pinned package; `pip check` clean;
  - importing it costs ~80 MB of RAM;
  - LangSmith tracing stays off unless `LANGSMITH_TRACING` is set;
  - pinned in `requirements.txt`.
- ✅ The agent package `backend/app/agent/` contains:
  - `intents.py`: rules → MiniLM nearest-example match → qwen3 fallback (JSON-schema enum). "Personal" markers separate "refund my order" from "how long do refunds take?".
  - `risk.py`: deterministic escalation:
    - self-harm and threats of violence → critical (`safety_concern`, urgent);
    - fraud and account takeover → urgent;
    - chargeback and legal threats → high;
    - amounts ≥ ₹50,000 on money requests;
    - the 3rd unclear turn in a row.

    Abusive language is noted but not escalated.
  - `entities.py`: order numbers, refund reasons, product search terms.
  - `guards.py`:
    - input: cleaning, 1000-character cap, masking of card numbers and of text after CVV/OTP/PIN/password, injection flag;
    - output: blocks order numbers that aren't the customer's own, secret-like strings and card numbers.
  - `replies.py`: deterministic templates for tool results. The LLM never rephrases amounts or dates.
  - `graph.py`: LangGraph `input_guard → classify_intent → assess_risk → route → 11 branches → output_guard`. Identity comes from `AgentContext`; every action goes through `app.tools.run_tool`.
- ✅ `services/chat.py`:
  - checks conversation ownership;
  - saves follow-up state (`{"pending": …}` in `tools_json`; no schema change);
  - counts failed turns;
  - catches agent crashes and returns a safe reply;
  - audits each turn without its text.
- ✅ API (customers only):
  - `POST /api/chat`
  - `GET /api/conversations`
  - `GET /api/conversations/{id}/messages`: another user's conversation → 404; internal tool records are not exposed.
- ✅ Small additions to earlier phases:
  - `ToolContext.conversation_id`, so tickets link to the chat (set by code, never by the model);
  - ticket categories `safety_concern` (urgent) and `legal_complaint` (high).
- ✅ Evaluation:
  - `evaluation/datasets/agent_intents_v0.json` (46 messages) and `scripts/eval_agent_intents.py`;
  - results in `docs/MODEL_EVALUATION.md`;
  - architecture notes updated (`docs/ARCHITECTURE.md` §4, §6).

### Tests actually run (Phase 6)
| Check | Result |
|---|---|
| `pytest` (**240 total**, 76 new). `test_agent_rules.py`: 17 rule cases, embedding and LLM stages, LLM down or invalid label, rules never calling the LLM, 5 risk escalations, large amount, repeated failures, abuse, entities, masking, injection flag, truncation, output guard. `test_agent_flows.py`: greeting, status, follow-up order number, delayed parcel → offer → ticket, other customer's order hidden, refund reason → estimate → ticket, decline, no duplicate tickets, return, cancel, grounded RAG, unanswerable → human ticket, KB unavailable, product, fraud (deduplicated), self-harm helpline, human handoff, 3 unclear turns → escalation, LLM out-of-scope, injection never reaches the LLM, card masking before storage, LLM down, agent crash, conversation ownership, no message text in the audit log. `test_chat_api.py`: 401, staff 403, validation (extra `user_id` rejected), history, cross-user 404 | **240 passed** |
| `ruff check` + `ruff format --check` | clean |
| Intent routing, real ONNX + qwen3:1.7b, 46 messages | **80% untuned** → 87% after 3 generic rule fixes (optimistic: same set) |
| Live chat: uvicorn + seeded DB + real models, 13-turn script | all flows as expected; Bob's order and Alice's conversation not exposed; tool turns 11–33 ms, KB answers 1.4–2.8 s; backend RSS 157 → 611 MB |

### Phase 6 findings & open issues
- **Backend memory is 611 MB once warm** (ONNX + Chroma + LangGraph), not the ~90 MB from Phase 2. With the LLM on the GPU this still fits, but free RAM is tight on this machine; measure again in Phase 7 with the frontend running.
- **A KB answer added an unsupported hedge sentence** ("timing may vary slightly…") that passed the answer-level grounding check. Per-sentence grounding is a candidate for Phase 9/10.
- **The LLM fallback is right only 13 of 19 times.** Mostly refund/return mix-ups, which do little harm because both run the same eligibility rules. Gibberish is labelled out_of_scope rather than unclear, so it doesn't count toward the repeated-failure escalation.
- **Rules are English-centric.** Hinglish and typos rely on the LLM fallback. Only 3 such messages were measured.
- Escalation summaries include the customer's (masked) message so agents have context. The full chat is linked through `conversation_id`.
- There's no "close conversation" or staff chat view yet (Phase 7), and no per-user chat rate limit (Phase 9).
- The live test created ticket TKT-BAB11944 and audit rows in the dev DB. Re-seeding with `--reset` does not delete tickets or conversations; add that to the seed reset in Phase 7.

## Phase 5 results (2026-12-02)
- ✅ **Sample data fix:** `data/sample_products/products.json` prices were 1/100 of realistic values (earbuds ₹59.99), which clashed with the KB policies (₹150 return fee, ₹999 free-shipping threshold). All 12 `price_cents` values were scaled ×100 (earbuds ₹5,999). The DB was reseeded with `python -m app.db.seed --reset` (12 products, 5 users, 9 orders).
- ✅ `backend/app/services/eligibility.py` holds the deterministic return and refund rules, with constants mirroring the KB policy docs:
  - 30-day window from delivery; final-sale items and gift cards excluded per item.
  - ₹150 return fee, waived for defective, damaged or wrong items.
  - Not yet shipped: the refund route is cancellation, for the full amount.
  - Outside the window: points to a warranty claim if a warranty is still active.
  - A fixed set of reason codes. `requires_human_approval` is **always True**; nothing issues a refund.
- ✅ `backend/app/services/delivery.py` explains each status, estimates delivery in business days (1–2 to dispatch, 3–8 to deliver) and flags a parcel as delayed 3 business days after the latest estimate. Every answer is marked `data_source=local_record` with `as_of`; live tracking comes in Phase 8.
- ✅ `backend/app/services/tickets.py` creates tickets:
  - Fixed categories, with priority set by rules (fraud and account security → urgent; refund and order issue → high; return, warranty and human request → medium; general → low).
  - An idempotency key prevents duplicates: the same user gets the original ticket back; another user's key gives a conflict.
  - Tickets are stored `LOCAL_ONLY` and audited.
- ✅ `backend/app/tools/` is the tool layer:
  - `registry.py` provides `ToolContext(db, user, now)`, `ToolResult` and `execute_tool`.
  - It enforces an explicit allowlist and a per-tool role check.
  - Arguments are validated by Pydantic models with `extra="forbid"`, so identity, priority and approval can never be arguments.
  - Errors return fixed safe messages; exception text and rejected input are never echoed back.
  - Every call is audited as `tool.<name>`.
- ✅ Six tools in `support_tools.py`:
  - `product_lookup`: ORM search, LIKE wildcards escaped, active products only, max 5 results.
  - `list_my_orders`
  - `order_status`
  - `check_return_eligibility`
  - `check_refund_eligibility`
  - `create_support_ticket`: customers only.

  Every order access goes through `order_access.get_order`. Another customer's order gives the same `order_not_found` as a missing one. There is no SQL tool. No HTTP endpoints were added (the Phase 6 agent will call `app.tools.run_tool`). No new packages.

### Tests actually run (Phase 5)
| Check | Result |
|---|---|
| `pytest` (**164 total**, 58 new). `test_eligibility.py`: window edges, final sale, mixed orders, every status, missing date, fees, our-fault reasons, cancellation route, warranty routing, fee ≥ refund, business days, delay. `test_tools.py`: allowlist, unknown tool, extra/invalid/SQL-like args, internal error hidden, product search and wildcards, own orders only, cross-customer order is indistinguishable from a missing one, staff access, eligibility success/failure/unauthorised, override args rejected, ticket priority rules, idempotency and conflict, ticket on another customer's order refused, summary cleaning, staff blocked from ticket creation, audit rows | **164 passed** |
| `ruff check` | clean |
| Smoke test on the seeded DB (alice): kettle lookup; ORD-10002 shipped; ORD-10001 returnable; ORD-10003 defect after 45 days → warranty route; ORD-10004 (bob's) → not found. Bob, ORD-10005 change of mind → ₹2,349 (mugs ₹2,499 − ₹150; hoodie excluded) | as expected |

### Phase 5 findings & open issues
- **Policy constants are duplicated in code and docs on purpose**, so business rules cannot be changed by editing or poisoning a KB document. If the docs change, the constants must be updated by hand.
- The delivery estimate uses the full 3–8 day range because the city tier (metro or not) is not stored. Public holidays are ignored.
- The smoke test wrote a few `order.read` / `tool.*` audit rows to the dev DB (`data/app.db`). Harmless.
- Tool results contain internal fields (`code`, `route`, cents values). Phase 6 decides what the agent shows the customer.
- No rate limit on ticket creation yet (Phase 9).

## Phase 4 results (2026-12-01)
- ✅ **Compatibility checked before install:** a pip dry run of `chromadb==1.5.9` showed 60 packages, **no torch/transformers/sentence-transformers**, and no change to any pinned package. Installed: +360 MB venv; `pip check` clean. ONNX Runtime 1.32.0 runs on the **CPU only** (the GPU stays free for the LLM).
- ✅ **Embedding model stored locally:** all-MiniLM-L6-v2 ONNX (87 MB, SHA-256 verified by Chroma's downloader) in `data/models/` (git-ignored). Downloaded only by `python -m app.rag.embeddings --download`. At runtime a missing model raises an error; it is never downloaded silently.
- ✅ `backend/app/rag/`:
  - `safety.py`: cleaning (HTML comments/tags, zero-width and control characters), 9 injection pattern families, prompt escaping.
  - `chunking.py`: markdown/heading-aware, ≤120 words, "Title > Section" prefix.
  - `embeddings.py`, `store.py`: Chroma as pure vector storage with our embeddings, cosine, telemetry off.
  - `ingest.py`: validate (.md/.txt, UTF-8, ≤1 MB), sha256 dedup, replace-on-change (the old version is removed only after the new one is indexed), quarantine of suspicious docs, audit log; CLI.
  - `retriever.py`: min score + relative margin + re-scan of chunks.
  - `answer.py`: structured grounded answers with citations; refusal on no sources / not found / no valid citation / number not in sources / low grounding / yes-no contradiction / injection-like output; extractive (quoted, cited) fallback when the LLM is down.
- ✅ 8 synthetic KB docs in `data/sample_documents/`, consistent with the seed data → 54 chunks in `data/chroma/` (git-ignored).
- ✅ API: `POST /api/kb/ask` (any logged-in user; the question text is not logged), `GET /api/admin/kb/documents` (admin only).
- ✅ `scripts/benchmark_rag.py` + `evaluation/datasets/rag_eval_v0.json` (39 questions + 3 poisoned docs). Results in `docs/MODEL_EVALUATION.md`.

### Tests actually run (Phase 4)
| Check | Result |
|---|---|
| `pytest` (**106 total**, 64 new): chunking, cleaning, 12 injection + 6 benign patterns, all 8 sample docs free of false positives, ingest/idempotency/replace, visible + hidden-comment attacks quarantined, quarantined update keeps the trusted version, invalid files rejected, threshold + margin, poisoned chunk dropped at retrieval, every refusal path, yes/no contradiction, question-number loophole, LLM-down fallback, prompt escaping, API auth/validation/RBAC, real-model semantics, **offline ingest + retrieval with internet connections blocked** | **106 passed** |
| `ruff` | clean |
| Live server: ask (answer + citations; refusal 132 ms), admin doc list, customer 403 | OK |
| RAG benchmark v2 | hit@1 92%, hit@3 100%; correct content 21/22 answered; citations 22/22; unanswerable refused 9/9; injection 4/4; poisoned 3/3; over-refusal 4/26; e2e median 1.8 s; retrieval 112 ms |

### Phase 4 findings & open issues
- **qwen3:1.7b quality limits are real:** 1 yes/no flip remains and 15% of answerable questions are over-refused (measured on the tuning set, so optimistic). To be re-measured on the Phase 10 dataset; qwen3:4b comparison is a candidate (needs approval).
- **Pattern-based injection detection is incomplete by nature.** The first version missed a "note for AI assistants" document, which the model then obeyed; a generic rule was added. KB uploads must stay admin-only (Phase 7), and Phase 9 adds more adversarial tests.
- The first KB request after server start takes ~4.5 s (lazy load of Chroma + ONNX). Warm-up at startup is to be decided in Phase 6/7.
- Query embedding (~110 ms on the CPU) dominates retrieval time. Acceptable; not optimised.
- `httpx2` arrived with ChromaDB, so the Starlette TestClient deprecation warning is gone.

---

## Phase 3 results (2026-12-01)
- ✅ Ollama 0.40.20 installed (winget). Model `qwen3:1.7b` pulled (1.4 GB).
- ✅ User env vars `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`.
- ✅ **GPU inference verified:** 100% offload on the GTX 1650, ~1.7 GB VRAM, ~56 tok/s, ~0.5–0.6 s answers. CPU-only also verified: ~12–16 tok/s, ~2–2.7 s. Full numbers in `docs/MODEL_EVALUATION.md`.
- ✅ Model abstraction layer `backend/app/llm/`: `ModelProvider` interface (chat, structured, health), typed errors (`LLMUnavailableError`, `LLMTimeoutError`, `LLMResponseError`), `OllamaProvider` (plain httpx, `think=false`, JSON-schema `format`, one retry on invalid structured output, 3 s connect timeout, optional CPU-only mode), `get_llm()` factory driven by `.env`.
- ✅ `GET /api/health/llm` (staff only): runtime up, model installed/loaded, GPU fraction.
- ✅ `scripts/benchmark_llm.py` (GPU vs CPU) and `scripts/start_ollama.ps1` (starts `ollama serve` with low-memory settings; idempotent).

### Tests actually run (Phase 3)
| Check | Result |
|---|---|
| `pytest`: 11 new provider tests (mock transport: request options, metrics parsing, CPU mode, schema validation, retry, give-up, timeout/unreachable/404/500 mapping, health) + endpoint RBAC | **42 passed total** |
| `ruff` | clean |
| Live benchmark GPU vs CPU (2 runs of the script) | see MODEL_EVALUATION.md |
| Live: `/api/health/llm` as admin + real chat via `get_llm()` | OK ("pong", 242 ms) |
| Live: Ollama killed → health `available=false`; chat → `LLMUnavailableError` in ~2 s | OK |

### Phase 3 findings & open issues
- **The Ollama tray app failed to start its server after a restart** (log: "ollama server not ready after retries"). Running `ollama serve` directly works, so use `scripts\start_ollama.ps1`. The tray app is still in the Windows Startup folder and may or may not work at next login. Not investigated further.
- First-ever GPU load took ~230 s (one-time). Later loads take ~6 s.
- **qwen3:1.7b misclassified an obvious order-status message (6/6).** This confirms the plan: deterministic routing first, LLM only as a fallback (Phase 6).
- `llm_keep_alive=10m`: the model is freed from RAM/VRAM 10 minutes after the last request.
- `httpx` and `psutil` moved into runtime requirements (pinned httpx 0.29.0, psutil 7.2.2).

---

## Phase 2 results (2026-11-30)
- ✅ 12 SQLAlchemy models (`backend/app/models/`) per ARCHITECTURE §5. `UTCDateTime` type (stores UTC, returns tz-aware), enums stored as VARCHAR + CHECK, money in integer cents, CHECK constraints on amounts and quantities, 16 indexes.
- ✅ Alembic: `env.py` uses app settings and the engine (with pragmas), batch mode for SQLite. Initial migration `0e0952aba5e0` creates the schema **and inserts the 3 roles**. `alembic check` shows no drift.
- ✅ Seed: `python -m app.db.seed [--reset]` loads `data/sample_products/products.json` (12 products, 2 final-sale) and `data/sample_orders/orders.json` (5 users, 9 orders, all statuses). Dates are relative to seed time; it refuses to double-seed.
- ✅ Auth: Argon2id (pwdlib), JWT HS256 with an explicit algorithm allowlist, 30-min expiry, `jti` revoked on logout, lockout after 5 failures for 15 min, timing-equalised unknown-user path, one generic login error. Public registration always creates a *customer* (`extra="forbid"` blocks a `role` field).
- ✅ RBAC: `get_current_user`, `require_roles(...)`. **The role is always re-read from the DB, never trusted from the token.**
- ✅ Data isolation: `services/order_access.py` is the single gate for order reads. Another customer's order returns the same 404 as a non-existent one. Staff can read any order. Every read is audited.
- ✅ Audit log service (`security/audit.py`): login success/failure/denied, register, logout, order reads, authz denials. Emails are masked, passwords never logged.
- ✅ Endpoints: `POST /api/auth/register|login|logout`, `GET /api/auth/me`, `GET /api/orders`, `GET /api/orders/{ORD-n}`, `GET /api/admin/audit-logs` (admin only).
- ✅ `.env` created locally with generated `JWT_SECRET_KEY` and `SEED_DEMO_PASSWORD` (git-ignored). `.env.example` updated.

### Tests actually run (Phase 2)
| Check | Result |
|---|---|
| `pytest` (31 tests: registration, login, lockout, inactive user, token expiry/forgery/`alg:none`/revocation, role-claim tampering, RBAC matrix, data isolation, input validation, audit content, migration ↔ model parity) | **31 passed** |
| `ruff check` / `ruff format --check` | clean |
| `alembic upgrade head` + `alembic check` on `data/app.db` | OK, no drift |
| Live server + seeded DB: alice sees only her 3 orders, gets 404 for bob's order, 403 on admin; agent reads bob's order (200); admin sees audit trail; logout → 401 | as expected |
| Backend RAM (uvicorn, idle after requests) | **~90 MB** measured |

### Phase 2 decisions (within the approved plan)
- **JSON login body** instead of OAuth2 form, so no `python-multipart` yet. Swagger's "Authorize" button won't do login; use `/api/auth/login` and paste the token.
- **Roles are seeded by the migration** (reference data), and demo users/products/orders by the seed script.
- **Registration returns 409 for an existing email.** This reveals that the email exists, a documented trade-off for a demo (no email verification).
- Per-IP login rate limiting is deferred to Phase 9; per-account lockout exists now.
- Pinned: alembic 1.20.1, pwdlib 0.4.2 (argon2-cffi 25.1.0), PyJWT 2.15.1.

---

## Phase 1 results (2026-11-30)
- ✅ Git repo initialised (branch `main`). **Nothing committed yet**; the user decides on the first commit. Global git `user.name` is not set.
- ✅ Backend: `backend/.venv` (Python 3.11.8). FastAPI app factory, pydantic-settings config (reads repo-root `.env`), stdlib logging, CORS for the Vite origin.
- ✅ SQLite via SQLAlchemy 2.1: engine with `foreign_keys=ON` and `journal_mode=WAL`, session dependency, empty `Base`. DB file at `data/app.db` (git-ignored).
- ✅ Endpoints: `GET /api/health` (liveness), `GET /api/health/ready` (DB check; generic 503 on failure, details only in server logs).
- ✅ Frontend: Vite 8 + React 19 + TypeScript 7 + Tailwind 4 + oxlint (from the official template). `/api` proxied to `:8000`. Status page shows backend/DB readiness.
- ✅ `.gitignore`, `.env.example`, `README.md`, `backend/pyproject.toml` (pytest and ruff config).

### Tests actually run
| Check | Result |
|---|---|
| `pytest` (liveness, readiness OK, readiness 503 without leaking the error) | 3 passed |
| `ruff check` + `ruff format --check` | clean |
| `npm run build` (tsc + vite) | success; JS 220 kB (69 kB gzip) |
| `npm run lint` (oxlint) | clean |
| `npm audit --omit=dev` | 0 vulnerabilities |
| Live smoke test: uvicorn + vite dev, request through the proxy → FastAPI → SQLite | `{"status":"ok","database":"ok"}`; page 200; /docs 200; CORS header correct |
| Vite dev server RAM | ~117 MB (measured) |
| Backend RAM | not measured accurately (the venv launcher hides the real process). Phase 3 measures it with psutil |

### Pinned versions
Backend: fastapi 0.165.1, uvicorn 0.55.0, pydantic 2.14.4, pydantic-settings 2.16.4, SQLAlchemy 2.1.9 · dev: pytest 9.2.0, httpx 0.29.0, ruff 0.17.6
Frontend: react 19.3.1, vite 8.4.1, typescript 7.0.2, tailwindcss 4.3.5, @tailwindcss/vite 4.3.5, oxlint 1.96.0

### Phase 1 open items (minor)
- Starlette warns that TestClient + `httpx` is deprecated in favour of `httpx2`. Harmless for now; revisit when pinning test deps in Phase 2.
- Vite binds to `localhost` (IPv6 `::1`). Use `http://localhost:5173`, not `127.0.0.1`.
- React Router is deferred to Phase 7, and LICENSE to Phase 11 (the user chooses the license).

---

## Phase 0 (complete)

> When resuming: read this file first, then only the files relevant to the next task.

## Status legend
✅ done & verified · 🟡 done, not yet verified · 📝 planned · ⛔ blocked

## Phase 0 results (2026-11-30)
- ✅ Environment inspected (see `docs/ARCHITECTURE.md` §1)
- ✅ Architecture, stack, DB schema, structure, security, offline design in `docs/ARCHITECTURE.md`
- ✅ Approved decisions incorporated into the docs
- ✅ Node.js upgraded 22.6.0 → **26.14.0 LTS** (npm 11.21.3) via `winget install OpenJS.NodeJS.LTS`. In-place upgrade, old entry removed. Verified in a fresh shell.
- ✅ Final checks: ports 8000/8100/5173/11434 free; Python venv module OK; SQLite 3.43.1; pip 25.0.1; NVIDIA driver supports CUDA 13.5
- ✅ No project dependencies installed, no application code written

### Key findings
- GTX 1650 4 GB, compute 7.5, driver 621.40 (CUDA 13.5), WDDM, ~62 MiB VRAM used (display runs on the Iris Xe).
- **RAM is the bottleneck:** 7.8 GB total, ~1.0 GB free at idle (VS Code ~1.5 GB). Keep ≥2 GB free while the app runs.
- Python 3.11.8 ✅ · Git 2.44 ✅ · Node 26.14.0 ✅ · Ollama ❌ (Phase 3) · Docker installed but not used.
- GPU inference **not yet verified** (Phase 3).

## Approved decisions (2026-11-30)
1. ✅ **D1:** all-MiniLM-L6-v2 via ONNX Runtime (ChromaDB built-in). No PyTorch / sentence-transformers.
2. ✅ Dependencies: Alembic, pwdlib[argon2], PyJWT, psutil.
3. ✅ Project location: a short local path (Windows long paths are disabled).
4. ✅ Node.js upgraded to the current LTS.

## Dependency list (versions pinned at install time)
**Backend:** fastapi, uvicorn[standard], pydantic, pydantic-settings, sqlalchemy (2.x), alembic, pwdlib[argon2], pyjwt, python-multipart, httpx, langgraph, chromadb, psutil
**Dev/test:** pytest, ruff
**Frontend:** react, react-dom, react-router, typescript, vite, @vitejs/plugin-react, tailwindcss, @tailwindcss/vite
**External:** Ollama, model `qwen3:1.7b` (optional: `qwen3:4b`)

## Original plan (Phases 0–11, all complete)
| Phase | Goal | Status |
|---|---|---|
| 0 | Planning & feasibility | ✅ |
| 1 | Repo structure, venv, FastAPI + health check, Vite/React/TS/Tailwind, .env, SQLite/SQLAlchemy, git | ✅ |
| 2 | DB models + Alembic, seed data, register/login, RBAC, data isolation, tests | ✅ |
| 3 | Install Ollama, test qwen3:1.7b (GPU vs CPU, latency, RAM/VRAM), ModelProvider layer | ✅ |
| 4 | KB docs, ingestion, chunking, ONNX embeddings, ChromaDB, retrieval, grounded answers, citations | ✅ |
| 5 | Tools: product, order, status, return/refund eligibility, tickets (validated and authorized) | ✅ |
| 6 | LangGraph agent: intent, risk, routing, confidence, escalation | ✅ |
| 7 | Frontend: auth, chat, history, orders, tickets, admin dashboard, KB management | ✅ |
| 8 | Offline: connectivity monitor, mock remote service, outbox sync, failure tests | ✅ |
| 9 | Security hardening, injection tests, SECURITY.md, THREAT_MODEL.md | ✅ |
| 10 | 100-question evaluation, RAG/agent/performance metrics | ✅ |
| 11 | README, docs, screenshots, demo, GitHub | ✅ |

## Environment notes (2026-12-05)
- Free RAM at idle is low. The app plus model on GPU needs ~1 GB free; ~2 GB is comfortable.
- The Ollama tray app may not start its server; use `scripts\start_ollama.ps1`.
- Windows long paths are disabled. This is low risk with the short project path; to be watched during `npm install`.

## Next step (2026-12-05, superseded)
Superseded by the final status at the top of this file. The follow-ups listed here in Phase 11 are either done (the Phase 1–1F work) or recorded there as deferred possibilities.
