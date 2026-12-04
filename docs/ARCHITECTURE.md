# Architecture — Offline-First Agentic AI Customer Support System

> **Status: implemented (Phases 1–11, 2026-12-05).** This is the Phase 0 design with the approved decisions. Notes in each section say where the build differs.
> Measured resource numbers are in §1 ("Measured"), [MODEL_EVALUATION.md](MODEL_EVALUATION.md) and [EVALUATION.md](EVALUATION.md). The Phase 0 estimates are kept for comparison.

---

## 1. Hardware & Environment Feasibility Report

Inspected on 2026-11-30.

| Item | Found | Assessment |
|---|---|---|
| CPU | Intel i5-11320H (4C/8T) | OK for CPU inference of ≤2B models (slow but usable) |
| RAM | 7.8 GB total, **~1.0 GB free** at inspection | **Primary bottleneck.** VS Code alone was using ~1.5 GB |
| Page file | 11 GB, ~2 GB in use | Safety net, but paging makes inference very slow |
| dGPU | GTX 1650, 4096 MiB VRAM, compute capability 7.5 (Turing), driver 621.40, WDDM | Compute 7.5 is in llama.cpp/Ollama's supported range. **Real GPU inference not yet verified** (Phase 3) |
| VRAM in use | 62 MiB | Good: the display is driven by the Iris Xe, so nearly all 4 GB is available |
| iGPU | Intel Iris Xe | Not used for inference |
| Disk | C: 81 GB free | Plenty (model ≈1.4 GB, Ollama ≈2 GB, deps ≈3 GB) |
| OS | Windows 11 Home 10.0.26300 | Native execution, no WSL needed |
| Python | 3.11.8 | Good: every planned library ships wheels for 3.11 |
| Node / npm | ~~v22.6.0~~ → **v26.14.0 / npm 11.21.3** (current LTS, upgraded in place via winget, verified in a new shell) | ✅ Meets Vite's requirement |
| CUDA (driver) | CUDA UMD 13.5 | Turing (7.5) is still supported by CUDA 13. GPU inference itself is verified in Phase 3 |
| SQLite (Python stdlib) | 3.43.1 | ✅ WAL mode and JSON functions available |
| Ports 8000 / 8100 / 5173 / 11434 | All free | API / mock service / Vite / Ollama |
| Git | 2.44 | OK |
| Ollama | **Not installed** | Install in Phase 3 |
| Docker | Installed, not running | **Not used.** Docker Desktop's VM would take 1–2 GB of RAM |
| Windows long paths | Disabled | Keep the project path short and watch for `node_modules` path errors |
| VC++ x64 runtime | Present | Needed by onnxruntime and llama.cpp |

### Measured (Phase 3, see MODEL_EVALUATION.md)
- qwen3:1.7b on GPU: **100% offloaded, ~1.7 GB VRAM, ~650 MB system RAM, ~56 tok/s, ~0.5–0.6 s per answer.**
- qwen3:1.7b CPU only: ~1.5 GB system RAM, ~12–16 tok/s, ~2–2.7 s per answer.
- FastAPI backend (idle, Phase 2): ~90 MB. Vite dev server: ~117 MB.

### Original Phase 0 estimates (kept for comparison)

| Component | System RAM | VRAM |
|---|---|---|
| Ollama + qwen3:1.7b (Q4_K_M, ~1.4 GB file, 4k ctx, full GPU offload) | ~0.3–0.6 GB | ~1.8–2.3 GB |
| Same model, CPU only | ~1.6–2.0 GB | 0 |
| qwen3:4b (Q4_K_M, ~2.5 GB file), optional comparison only | ~0.4–0.8 GB | ~3.2–3.8 GB (tight; may only partially offload) |
| FastAPI + SQLite + ChromaDB + MiniLM **via ONNX** | ~0.3–0.45 GB | 0 |
| The same stack using sentence-transformers + PyTorch | ~0.8–1.2 GB | 0 |
| Vite dev server + one browser tab | ~0.4–0.6 GB | 0 |

**Conclusion: the project is feasible on this laptop.** Two conditions apply:

1. The LLM runs on the GPU. If it falls back to the CPU, Qwen3 1.7B still fits, but more slowly.
2. Free RAM stays above ~2 GB while the app runs. Close extra VS Code windows and browser tabs, leave Docker stopped, and allow only one loaded model (`OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`).

---

## 2. Recommended Architecture

```
┌──────────────────────── React + TS + Vite + Tailwind ────────────────────────┐
│  Customer: login · chat · history · orders · tickets                         │
│  Admin/Agent: tickets · escalations · KB docs · audit · sync/health status   │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │ HTTPS-ready REST (JSON), JWT bearer
┌──────────────────────────────────▼───────────────────────────────────────────┐
│ FastAPI  ─ api/ (routers) ─ security/ (authN, RBAC, rate limit, audit)        │
│   │                                                                           │
│   ├── agent/  LangGraph workflow (deterministic routing first)               │
│   │     ├── tools/  allowlisted, typed, permission-checked                    │
│   │     ├── rag/    ingest → chunk → embed(ONNX MiniLM) → ChromaDB → cite     │
│   │     └── llm/    ModelProvider interface → OllamaProvider (qwen3:1.7b)      │
│   ├── services/  deterministic business rules (refund, return, priority…)    │
│   ├── sync/      connectivity monitor + outbox worker (idempotent, retries)   │
│   └── db/        SQLAlchemy 2.0 + Alembic → SQLite (WAL mode)                 │
└──────────┬──────────────────────────────┬─────────────────────────────────────┘
           │ localhost:11434              │ http (only when online)
     ┌─────▼─────┐                  ┌─────▼──────────────────────────┐
     │  Ollama   │                  │ mock_services/ (tiny FastAPI)  │
     │ qwen3 1.7B│                  │ shipping status + helpdesk API │
     └───────────┘                  │ with fault injection toggles   │
                                    └────────────────────────────────┘
```

### Key design decisions (and changes from the original brief)

| # | Decision | Why |
|---|---|---|
| D1 | **Run all-MiniLM-L6-v2 through ONNX Runtime (ChromaDB's built-in embedding function) instead of sentence-transformers + PyTorch.** ✅ *Approved 2026-11-30.* | Same model and the same 384-dim vectors, without PyTorch. Saves ~2 GB of disk and ~0.5–0.8 GB of RAM, which matters on 8 GB. sentence-transformers stays as a fallback if retrieval quality differs. |
| D2 | **Deterministic routing first; the LLM is a fallback classifier.** Intent comes from regex/keyword rules plus nearest-example matching on MiniLM embeddings. Only low-confidence messages go to the LLM, using JSON-schema output. | More reliable, faster, testable and cheaper than calling the LLM for every step. A 1.7B model is weak at classification. |
| D3 | **The LLM never chooses identities or arguments for sensitive tools.** `user_id` always comes from the JWT. Order numbers are extracted by regex and then ownership-checked. | Prompt injection cannot then lead to cross-customer data access. |
| D4 | **The system never issues a refund.** It only computes eligibility (Python) and creates a refund-request ticket for a human. | Keeps every financial action with a human. |
| D5 | **Qwen3 runs with thinking disabled** (`think: false`), a 4k context, and temperature ≈0.2. | Thinking tokens would multiply latency on a GTX 1650. |
| D6 | **Talk to Ollama directly over its HTTP API with httpx**, behind our own `ModelProvider` interface. No LangChain LLM wrappers. | One fewer heavy dependency, and swapping models stays trivial. |
| D7 | **Alembic for migrations.** | Standard, small, and makes schema changes safe. |
| D8 | **A mock remote service runs as a separate small process** (shipping status and central helpdesk). | Stopping it gives a *real* network failure for offline testing, not a simulated flag. |
| D9 | **pwdlib with Argon2** for password hashing, **PyJWT** for tokens. | passlib is unmaintained and breaks with newer bcrypt. pwdlib is what current FastAPI docs use. |
| D10 | In the final build, FastAPI serves the built React files, so the app is one process plus Ollama. ✅ *Implemented in Phase 11* (`SERVE_FRONTEND=true`, `app/web.py`; see [DEPLOYMENT.md](DEPLOYMENT.md)). | Saves RAM; there is no dev server in demo mode. |

---

## 3. Final Technology Stack

| Area | Choice |
|---|---|
| LLM runtime | Ollama (native Windows) |
| LLM | `qwen3:1.7b` Q4_K_M; `qwen3:4b` only for an optional comparison |
| Embeddings | all-MiniLM-L6-v2 (ONNX, via ChromaDB), approved (D1). No PyTorch. sentence-transformers is used only if a measured quality problem appears, and only with approval |
| Vector store | ChromaDB, persistent local mode (embedded, no server) |
| Orchestration | LangGraph |
| Backend | FastAPI, Pydantic v2, pydantic-settings, SQLAlchemy 2.0, Alembic, SQLite |
| Auth | pwdlib[argon2], PyJWT (approved) |
| Migrations | Alembic (approved) |
| HTTP client | httpx (Ollama, mock services, tests) |
| Monitoring | psutil (CPU/RAM, approved), nvidia-smi for GPU stats (nvidia-ml-py only if needed, with approval) |
| Frontend | React, TypeScript, Vite, Tailwind CSS v4, React Router |
| Testing | pytest, FastAPI TestClient, custom evaluation scripts |
| Quality | ruff (lint and format) |

Exact versions are pinned in `requirements.txt` / `package-lock.json` at install time, after compatibility checks (Phase 1).

---

## 4. Model Recommendation

**Start with `qwen3:1.7b` (Q4_K_M) on Ollama, GPU offload, `num_ctx=4096`, thinking off.**

- It should fit fully in 4 GB of VRAM with room to spare, which keeps system RAM free.
- Its job is narrow: phrase grounded knowledge-base answers and act as a fallback intent classifier. It makes no decisions.
  - *Phase 6 change:* tool results (status, eligibility, refund estimates, tickets) are turned into text by deterministic templates, not by the LLM. A 1.7B model rephrasing them could change an amount or a date, and templates take ~20 ms instead of ~1 s.
- **Caveats, to verify in Phase 3:**
  - Ollama detecting the GTX 1650 is not proof of GPU use. We will check `ollama ps` (the "100% GPU" column), VRAM before and after, and tokens/sec.
  - Small models can drift from instructions and produce invalid JSON. We mitigate this with Ollama's `format` (JSON schema), validation, retry, and a deterministic fallback.
  - If the GPU path fails, we continue on CPU. Estimated 8–15 tok/s for 1.7B; to be measured.
- `qwen3:4b` is tried only if Phase 3 measurements show enough headroom, and is compared on the same evaluation set.

---

## 5. Database Design (SQLite, SQLAlchemy 2.0)

Conventions: integer PKs, UTC timestamps, **money stored as integer cents**, enums as constrained strings, synthetic data only.

| Table | Key columns | Notes |
|---|---|---|
| `roles` | id, name (`customer`/`support_agent`/`admin`) | Seeded |
| `users` | id, email (unique), password_hash, full_name, role_id→roles, is_active, failed_login_count, locked_until, created_at | No plaintext secrets; lockout after repeated failures |
| `revoked_tokens` | jti (PK), expires_at | Server-side logout for JWTs |
| `products` | id, sku (unique), name, category, description, price_cents, stock_qty, warranty_months, is_final_sale, is_active, updated_at | Description is treated as untrusted text |
| `orders` | id, order_number (unique, e.g. `ORD-10001`), user_id→users (indexed), status, placed_at, shipped_at, delivered_at, carrier, tracking_number, total_cents, ship_city, ship_country, status_source (`local`/`remote`), status_synced_at | Only coarse address data is stored (privacy) |
| `order_items` | id, order_id→orders, product_id→products, quantity, unit_price_cents | |
| `conversations` | id, user_id→users (indexed), title, status, created_at, updated_at | |
| `messages` | id, conversation_id→conversations (indexed), sender (`user`/`assistant`/`system`), content, intent, sources_json, tools_json, latency_ms, created_at | Sources and tools stored for explainability |
| `support_tickets` | id, ticket_number (unique), user_id, conversation_id?, order_id?, category, priority, status, escalation_reason, summary, assigned_to→users?, idempotency_key (unique), remote_id?, sync_state, created_at, updated_at | |
| `audit_logs` | id, created_at (indexed), actor_user_id?, action, resource_type, resource_id, outcome, details_json (sanitized) | Append-only via the service layer |
| `kb_documents` | id, filename, title, category, sha256 (unique), chunk_count, status, uploaded_by, created_at | Tracks what is in ChromaDB |
| `sync_outbox` | id, operation, payload_json, idempotency_key (unique), status (`pending`/`in_progress`/`done`/`failed`/`conflict`), attempts, next_attempt_at, last_error, created_at, updated_at | Offline queue |

---

## 6. Agent Workflow (LangGraph)

```
load_context (user from JWT — never from LLM)
  → input_guard (length limits, injection heuristics, PII masking for logs)
  → classify_intent (rules → embedding similarity → LLM fallback w/ JSON schema)
  → assess_risk (deterministic: legal threats, fraud, account takeover, chargebacks,
                 self-harm, abuse, large amounts, repeated failures)
  → route:
      policy/faq        → rag_retrieve → grounded_generate → grounding_check
      product           → product_lookup tool → generate
      order_status      → extract order no. → order_lookup (ownership check)
                          → [online? refresh from shipping : mark as cached] → interpret → generate
      return/refund     → order_lookup → eligibility service → explain decision → offer ticket
      missing_info      → ask a clarifying question (e.g. "Which order number?")
      out_of_scope      → templated polite decline
      human/high-risk/low-confidence → create ticket → tell customer it was escalated
  → output_guard (no secrets/other users' data; policy answers must cite a source,
                  otherwise "I don't have that information" + offer escalation)
  → persist message + audit log

As built in Phase 6 (`backend/app/agent/`):
- **Explicit escalation vs. ticket offers:**
  - Explicit human requests and high-risk messages create a ticket immediately.
  - Delayed parcels, eligible returns or refunds, cancellations, warranty cases and unanswerable questions *offer* a ticket instead. It is created only after the customer says yes.
  - The idempotency key is per conversation + category + order, so repeating "yes" never duplicates a ticket.
- **Multi-turn state** (waiting for an order number or a refund reason, or a ticket offer that is still open) is saved as a `{"pending": …}` entry in the assistant message's `tools_json`. No schema change was needed, and conversations survive restarts.
- **Injection:** a message flagged as an injection attempt is classified by rules and embeddings only. It never reaches the LLM, and the attempt is audited.
- **Self-harm and threats of violence** create an urgent `safety_concern` ticket, and the reply includes a helpline (India: Tele-MANAS 14416, emergency 112).
- The chat API is customer-only for now. Staff views come in Phase 7.
```

This changes the brief's 11-step sequence in one way: authentication happens in the API layer *before* the graph, and confidence/grounding checks sit at the end of each branch rather than in one generic node. Each branch can then use a check suited to it.

---

## 7. Security Architecture (overview — full threat model in Phase 9)

> Phase 9: the full threat model, findings and fixes are in [THREAT_MODEL.md](THREAT_MODEL.md); controls and the production checklist are in [SECURITY.md](../SECURITY.md).

- **AuthN:** Argon2 hashes, short-lived JWT access tokens (~30 min) with a `jti`, server-side revocation on logout, login rate limiting and lockout.
- **AuthZ:** RBAC dependency on every route. Customer queries are always filtered by `user_id` from the token. Support agents and admins get separate routers.
- **Tools:** explicit allowlist per role. Every tool has Pydantic input and output schemas, runs ORM queries only, and gets the caller's identity injected by the code, never by the model. No shell, filesystem or raw SQL tools.
- **Prompt injection:** retrieved and tool content is wrapped in clearly delimited "untrusted data" blocks. The system prompt states that this content is data. Documents are scanned for injection patterns at ingestion (flagged ones are quarantined for admin review). Permissions are enforced in code, so a successful injection can at most change wording, not access.
- **Privacy:** logs mask emails, phone numbers, tokens and card-like numbers. Errors are generic to the client and detailed only in server logs. Address data is kept coarse.
- **Audit:** logins (success and failure), order access, tool calls, ticket create and update, admin actions, escalations, authorization denials.
- **Uploads:** admin-only, `.md`/`.txt` (PDF optional later), size limits, hash dedup.

---

## 8. Offline-First Design

**Everything core is local:** Ollama, embeddings, ChromaDB, SQLite, and the frontend served from localhost. "Offline" means the *remote* services (internet and the mock shipping/helpdesk) are unreachable.

- **Connectivity monitor:** a background task probes the mock remote `/health` with a short timeout and keeps the state `online` / `offline` / `degraded`. The state is exposed at `/api/system/status`, and the UI shows a banner.
- **Freshness labeling:** every order status response carries `source: "live" | "cached"` and `as_of`. Offline answers say, for example, "as of 3 Dec 14:05 (cached — live tracking unavailable offline)". The system never claims live data while offline.
- **Outbox pattern:** operations that need the remote side (pushing a new ticket to the central helpdesk, refreshing order status) go into `sync_outbox` in the same DB transaction as the local change.
- **Worker:** when online, it processes the outbox with exponential backoff and a max attempt count. After that, items become `failed` and are visible to admins.
- **Idempotency:** each operation has a UUID `Idempotency-Key` header. The mock service deduplicates on it, so retries cannot create duplicate tickets.
- **Conflicts:** remote is the source of truth for shipping status, compared by `updated_at`. For tickets, local edits made while offline that conflict with a newer remote change are marked `conflict` and shown to an admin, never silently overwritten.

---

## 9. Project Structure (changes from the brief)

```
customer-support-agent/
├── backend/
│   ├── app/
│   │   ├── api/          # routers
│   │   ├── core/         # config, logging
│   │   ├── db/           # engine, session, base   (brief: database/)
│   │   ├── models/       # SQLAlchemy models
│   │   ├── schemas/      # Pydantic schemas
│   │   ├── security/     # auth, RBAC, audit, masking
│   │   ├── services/     # deterministic business rules
│   │   ├── llm/          # NEW: model abstraction layer
│   │   ├── rag/
│   │   ├── tools/
│   │   ├── agent/        # LangGraph graph      (brief: agents/)
│   │   ├── sync/         # NEW: connectivity + outbox worker
│   │   └── main.py
│   ├── alembic/          # NEW: migrations
│   ├── tests/
│   └── requirements.txt
├── mock_services/        # NEW: mock shipping + helpdesk (separate process)
├── frontend/             # React + TS + Vite + Tailwind
├── data/                 # sample docs, products, orders (synthetic)
├── evaluation/           # datasets/, scripts/, results/
├── docs/
├── scripts/              # seed, run, benchmark helpers
└── PROJECT_STATUS.md, README.md, .env.example, .gitignore, LICENSE
```

`llm/` and `sync/` are separated because they are swappable or independently testable concerns. `mock_services/` lives outside `backend/` so it runs, and fails, as a separate process.

---

## 10. Risks & Limitations

| Risk | Impact | Mitigation |
|---|---|---|
| Only ~1 GB of RAM free at idle | Paging makes everything slow | ONNX embeddings, one loaded model, no Docker, a short "close these apps" checklist, measured memory budget |
| ~~GTX 1650 GPU path unverified~~ | — | ✅ Verified in Phase 3: 100% GPU offload. CPU fallback also tested |
| 1.7B model quality (hallucination, weak JSON) | Wrong or ungrounded answers | LLM only phrases; facts come from tools and RAG; grounding check; JSON-schema output plus a deterministic fallback |
| No large "judge" model for faithfulness evaluation | Weaker answer-quality metrics | Gold labels plus deterministic checks (citations, refusal correctness, key-fact matching), optional qwen3:4b judge, manual review of a sample. Documented honestly |
| ChromaDB's dependency footprint is large | Install size and conflicts | Install into an isolated venv; pin versions |
| ~~Node 22.6 is below Vite's requirement~~ | — | ✅ Resolved: Node 26.14.0 LTS installed |
| Long paths disabled | `npm install` path errors | Short project path; enabling long paths is optional |
| Windows Defender scanning | Slow installs | Acceptable; optionally exclude the project folder |
