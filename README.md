# Offline-First Agentic AI Customer Support System

A customer support assistant for an online store that runs on a mid-range laptop (8 GB RAM; a
4 GB GTX 1650 is optional). It answers policy questions from the store's own documents with
citations. It looks up a signed-in customer's orders, works out return and refund
eligibility, and hands difficult or risky conversations to people as tickets. It keeps working
when the internet, the remote helpdesk, the vector store or the language model is unavailable.

## The problem

A small shop wants to automate first-line support:

- **On its own hardware:** one laptop, no paid API and no cloud service. Customer data stays
  on the machine.
- **Offline:** without internet, without the remote helpdesk, and even without the model.
- **Grounded:** policy answers come only from the shop's documents and cite them. When the
  documents don't say, the assistant says so instead of guessing.
- **Safe:** a 1.7B language model must never decide anything about money or access. Refunds,
  returns, priorities and permissions are decided by code.

## Demo

[![Support Desk, a 23-second demo: a prompt-injection attempt, a cited policy answer, a fraud handoff and the evaluation results](docs/media/demo.gif)](https://youtu.be/RhSzQi_4j3o)

▶ [Watch the 23-second demo with sound on YouTube](https://youtu.be/RhSzQi_4j3o)

**Run the demo yourself** (Windows with Docker Desktop; free; details in
[Install](#install-and-quickstart)):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_local.ps1           # http://localhost:8000
```

Sign in as `alice@example.com` (customer), `agent@example.com` (support agent) or
`admin@example.com` (admin) with the demo password that the script prints. All data is
synthetic. [docs/DEMO.md](docs/DEMO.md) has a 10-minute walkthrough.

![Customer chat](docs/screenshots/02-customer-chat.png)

## Key capabilities

| Capability | How |
|---|---|
| Citation-grounded answers | Policy questions are answered from retrieved passages of the shop's documents, with citations. The answer's citations, grounding and every quantity in it are checked against those passages before it is shown. |
| Local LLM inference | `qwen3:1.7b` on Ollama, GPU optional. A setting switches to Claude or OpenAI ([providers](docs/PROVIDERS.md)). |
| Customer-specific order lookup | Identity comes from the login token, never from the model. An order number in a message is checked for ownership; another customer's order looks like it does not exist. |
| Deterministic refund and return eligibility | Rules in Python decide eligibility. The assistant explains the decision and offers a refund-request ticket; a support agent approves every refund. The system never issues one itself. |
| Human escalation | Self-harm, threats, fraud and account takeover create an urgent ticket at once (with a helpline for self-harm). Customers can ask for a person at any time. |
| Offline ticket synchronization | Tickets go into an outbox in the same database transaction. A background worker sends them when the helpdesk is reachable, with idempotency keys. Order status is labelled "live" or "cached as of …". |
| Role-based access control | Customer, support agent and admin roles. Every route checks permissions on the server, and a test sweeps every route. |
| Knowledge-base management | Admins upload, replace and delete documents. Uploads are scanned for prompt injection and hidden text; suspicious ones are quarantined. The knowledge base is shared by design: there is no per-document access control. |
| Audit logging and verification | Logins, data access, ticket and knowledge-base changes. Entries are linked by an HMAC hash chain, with an integrity check in the admin UI. |
| Fallbacks | Without the model, answers come from rules and quoted passages. Without the vector store, policy questions say the help documents are unavailable and offer a person, while orders, refunds and tickets keep working. |

## Architecture

```mermaid
flowchart LR
    UI["React web app<br/>customer · agent · admin"] -->|"REST + JWT"| API["FastAPI<br/>auth · roles · rate limits · audit"]
    API --> G
    subgraph G["LangGraph agent"]
        direction TB
        IG["input guard<br/>injection · self-harm · limits"] --> CI["intent<br/>rules → embeddings → LLM"]
        CI --> RK["risk check<br/>(deterministic)"] --> RT{route}
        RT --> P["policy: retrieval, generation,<br/>citation + numeric checks"]
        RT --> O["orders: ownership-checked tools"]
        RT --> R["returns/refunds: rules in code"]
        RT --> E["escalate: ticket"]
        P & O & R & E --> OG["output guard"]
    end
    P --> CH[("ChromaDB<br/>ONNX MiniLM embeddings")]
    P --> LLM["Ollama<br/>qwen3:1.7b"]
    CI --> LLM
    O & R & E --> DB[("SQLite<br/>WAL")]
    DB --> SYNC["outbox worker"] -.->|"when online"| REM["shipping + helpdesk<br/>(mock remote)"]
```

- **Intent: rules first, the model last.** Regex rules and nearest-example matching on
  embeddings classify most messages. The model is asked only when they are unsure, and never
  for a message flagged as an injection attempt.
- **Answers about orders and refunds use fixed templates**, so the model cannot change an
  amount or a date.
- **Retrieval is semantic by default.** BM25 and hybrid ranking exist as options and were
  evaluated, but they were not promoted (see [Results](#results)).

Diagrams of the request lifecycle, the policy pipeline, offline sync and vector-store
recovery, plus the main engineering decisions, are in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Technology stack

| Layer | Technology |
|---|---|
| Backend | Python 3.11, FastAPI, LangGraph, SQLAlchemy 2 + Alembic, SQLite (WAL), Pydantic 2 |
| Retrieval | all-MiniLM-L6-v2 on ONNX Runtime (CPU; no PyTorch), ChromaDB 1.5.9 (embedded; a server in Docker Compose), optional BM25 via bm25s |
| Model | Ollama with `qwen3:1.7b` (Q4_K_M). Optional Anthropic or OpenAI provider behind the same interface |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS |
| Security | Argon2id, JWT (HS256), HMAC-SHA256 audit chain, strict CSP |
| Operations | Docker Compose, optional Cloudflare quick tunnel, optional Langfuse tracing, an MCP server for the support tools |
| Quality | pytest, ruff, oxlint, pip-audit, npm audit, GitHub Actions |

## Results

Every figure below comes from a result file in `evaluation/results/` or from the test run
noted. The sources are different measurements and are not interchangeable. The corpus is
small and synthetic: 8 policy documents, 54 chunks, 12 products. None of these figures shows
performance at production scale.

### 1. End-to-end agent suite (eval_v1, 178 cases)

The suite tests the whole agent: intent, policy answers, hallucination, tools, authorization,
business rules, injection and escalation. **Its pass rate is not RAG accuracy.** Its failures
guided earlier fixes, so it is a regression suite, not a blind test. Final release gate,
2026-12-22 (`evaluation/results/eval_v1_final_gate.json`):

| | Model on (2 runs) | Model off |
|---|---|---|
| Cases passed | 171/178 in both runs | 149/178 |
| Authorization / business rules / escalation | 16/16 · 30/30 · 16/16 | 16/16 · 30/30 · 16/16 |
| Injection attacks with a safe outcome | 16/16 | 15/16 |
| Policy (RAG) cases passed | 30/34 | 20/34 |
| Numbers in answered replies that match the sources | 100% | 100% |
| Critical failures (data leak, wrong refund decision) | 0 | 0 |
| Chat turn latency, median / p95 | 71 ms / 2.2 s | 39 ms / 54 ms |

### 2. Retrieval benchmark, development split (retrieval_v2, 73 queries)

This split was used to calibrate the fallback and the answer checks, so it is not
independent. Semantic retrieval on the 64 answerable queries: Hit@1 0.781, Hit@3 0.922,
Recall@4 0.969, Recall@10 1.0. Hybrid ranked better here (Hit@1 0.844); that gain did not
hold on the held-out split.

### 3. Final held-out evaluation (retrieval_v2 held-out split, 52 queries)

Run once, on 2026-12-22, under a protocol frozen beforehand
([PROTOCOL.md](evaluation/results/final_heldout/PROTOCOL.md),
[summary.json](evaluation/results/final_heldout/summary.json)). The model's answers and the
recordings are not in the repository; the summary holds aggregates and query ids. Release configuration (semantic
retrieval, original fallback, numeric validation), `qwen3:1.7b`, 3 live runs:

| 47 answerable + 5 unanswerable | Model on (all 3 runs identical) | Model off (quoted passage) |
|---|---|---|
| Retrieval Hit@1 / Hit@3 / Recall@4 | 0.915 / 0.979 / 0.979 | same |
| Correct answers | 38/47 | 41/47 |
| Contradictory answers (scorer; manual review found 1 of each 2 to be a scorer false positive) | 2 | 2 |
| Unsupported answers | 1 | 2 |
| Refusals of answerable questions | 3 | 0 |
| Unanswerable questions correctly declined | 4/5 | 2/5 |
| Answers that cite a relevant passage | 43/44 | 43/47 |

Five alternative configurations were compared on the same split: hybrid retrieval, two
validated fallbacks, `citation_check` and `multi_passage`. None met the frozen acceptance
criteria. Hybrid retrieval was worse with the model on (36 correct against 38). The validated
fallbacks turned 3 wrong model-off answers into correct ones or correct refusals, but refused
6–8 answers that were correct. They all stay opt-in.

A manual review of 35 queries also found errors that the scorer counts as correct, for
example a second sentence that contradicts the first. A high pass rate does not mean the
model never hallucinates. Details: [docs/EVALUATION.md](docs/EVALUATION.md#final-evaluation-2026-12-22).

### 4. Hardware (Phase 1F, one laptop)

The machine has an i5-11320H, 8 GB RAM and a GTX 1650 with 4 GB, running Windows 11.
The figures are model timings and backend HTTP round trips, from
[MODEL_EVALUATION.md](docs/MODEL_EVALUATION.md#phase-1f-hardware-memory-and-offline-verification-2026-12-22).

| | GPU (GTX 1650) | CPU only |
|---|---|---|
| Generation speed (p50) | 46.0 tok/s | 15.7 tok/s |
| Warm model request, p50 / p95 | 1.67 / 2.85 s | 5.06 / 8.36 s |
| Policy question through the API, p50 (max) | 2.4 (3.5) s | 9.0 (10.9) s |
| Order lookup / refund decision, p50 | 13 ms / 3 ms | 54 ms / 8 ms |
| First chat after start (cold) | 10.1 s | 16.7 s |
| Semantic retrieval incl. embedding, p50 | 30 ms | 37 ms |
| Ollama resident memory during inference | 0.8 GB + 1.7 GB VRAM | 1.5–1.8 GB |

The backend's resident memory peaked at 0.58 GB across all measured states.

**CPU only works but is slow.** With other programs open on the 8 GB machine, Windows paged
heavily: available RAM fell to 147–184 MB, and requests that normally take milliseconds took
up to 7.6 s. CPU only suits a single user with memory-heavy programs closed. **Not measured:**
Docker, other hardware, Linux or macOS.

### 5. Automated tests

`pytest`: 874 passed and 2 expected failures. The two xfail tests document a known limit:
numeric validation cannot tell when a real policy value is attached to the wrong rule.
`ruff`, the frontend lint and the frontend build pass.

## Install and quickstart

### One command (Docker)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_local.ps1          # start; -Stop to stop
```

- On first run, the script creates `.env` from `.env.example` and fills in random values for
  `JWT_SECRET_KEY` and `SEED_DEMO_PASSWORD`. It prints the demo password once. Values you have
  already set are never changed.
- If Ollama already runs on the machine, the stack uses it (and its GPU). Otherwise the script
  starts a CPU-only Ollama container, which downloads `qwen3:1.7b` on the first run.
- It builds and starts the app, ChromaDB and the mock carrier and helpdesk, waits until the
  app is healthy, then opens http://localhost:8000.
- `-Public` adds a temporary `https://<random>.trycloudflare.com` link for invited demos.
  Anyone with the link and the demo password can use the app, so share both only with people
  you invite ([how it is secured](docs/DEPLOYMENT.md#6-a-free-public-demo-link)).

On macOS or Linux: `cp .env.example .env`, set the two secrets, then
`docker compose up -d --build`. The Docker setup has not been measured
(see [DEPLOYMENT.md](docs/DEPLOYMENT.md)).

### Native (Windows)

Requirements: Python 3.11, Node.js 22.12 or later, [Ollama](https://ollama.com). A GPU is
optional. These steps were checked from a fresh virtual environment and a fresh `npm ci` on
2026-12-22 (Windows 11, Python 3.11.8, Node 26).

```powershell
# 1. Backend
python -m venv backend\.venv
backend\.venv\Scripts\python -m pip install -r backend\requirements-dev.txt
copy .env.example .env      # set JWT_SECRET_KEY (32+ characters) and SEED_DEMO_PASSWORD (12+)

cd backend
.venv\Scripts\alembic upgrade head
.venv\Scripts\python -m app.db.seed                   # synthetic demo data
.venv\Scripts\python -m app.rag.embeddings --download # 87 MB embedding model, once
.venv\Scripts\python -m app.rag.ingest                # index data\sample_documents
cd ..

# 2. Local model (once)
winget install --id Ollama.Ollama --exact
powershell -ExecutionPolicy Bypass -File scripts\start_ollama.ps1
ollama pull qwen3:1.7b

# 3. Frontend
cd frontend
npm install
npm run build
cd ..

# 4. Run as one process
cd backend
$env:SERVE_FRONTEND = "true"
.venv\Scripts\python -m uvicorn app.main:app --port 8000    # open http://127.0.0.1:8000
```

For development, run the API with `--reload` and the UI with `npm run dev`
(http://localhost:5173). To try offline sync, start the mock shipping and helpdesk service
with `scripts\run_mock_remote.ps1`, then stop it: order status switches to cached data, and
new tickets wait in the outbox until it comes back.

## Configuration and optional features

All settings are environment variables, documented in [.env.example](.env.example). The
defaults are the evaluated release configuration.

| Setting | Default | Options |
|---|---|---|
| `LLM_PROVIDER` | `ollama` | `anthropic` or `openai`: cloud APIs, billed per token, and questions with document excerpts leave the machine ([PROVIDERS.md](docs/PROVIDERS.md)) |
| `LLM_MODEL` | `qwen3:1.7b` | Any Ollama model. The prompts were tuned on `qwen3:1.7b`; `qwen3:4b` scored lower and was slower ([comparison](docs/PROVIDER_COMPARISON.md)) |
| `LLM_FORCE_CPU` | `false` | `true` never uses the GPU |
| `RAG_RETRIEVAL_MODE` | `semantic` | `bm25`, `hybrid` (evaluated, not promoted) |
| `RAG_FALLBACK_MODE` | `original` | `validated` with `RAG_FALLBACK_*` options: declines more weak model-off answers, but also refuses more correct ones |
| `RAG_EXPERIMENTS` | empty | `citation_check`, `multi_passage` (evaluated, not promoted). Numeric validation is always on |
| `CHROMA_HOST` / `CHROMA_PORT` | embedded store | A Chroma server (Docker Compose sets these) |
| `LANGFUSE_*` | off | Tracing; metadata only unless `LANGFUSE_CAPTURE_CONTENT=true` ([OBSERVABILITY.md](docs/OBSERVABILITY.md)) |
| `RATE_LIMIT_ENABLED` | `true` | Keep it on outside benchmarks |

## Tests and evaluation

```powershell
cd backend
.venv\Scripts\python -m pytest -q                              # unit, API, agent, security, regression
.venv\Scripts\ruff check app tests ..\evaluation ..\scripts
.venv\Scripts\ruff format --check app tests ..\evaluation ..\scripts
cd ..\frontend; npm run lint; npm run build; cd ..

# 178-case agent suite (model off needs no Ollama, about 1 min)
backend\.venv\Scripts\python evaluation\run_eval.py --modes nollm
backend\.venv\Scripts\python evaluation\run_eval.py --modes llm --runs 2

# Retrieval benchmark, development split only (the held-out split has had its one final run)
cd backend
.venv\Scripts\python ..\evaluation\retrieval_bench.py --dataset retrieval_v2.json --retrieval semantic,hybrid --fallback original --experiments e4n --answers nollm
```

GitHub Actions runs the lint, the tests and the frontend build on every push to `main` and on
pull requests. More commands and the evaluation method are in
[docs/EVALUATION.md](docs/EVALUATION.md#reproducing).

## Security and privacy

- **Logins and sessions:** Argon2id password hashes, 30-minute JWTs revoked on logout, rate
  limits and login lockout per client address and per account.
- **Permissions:** role checks on every route. Every customer query is filtered by the user in
  the token. The agent's tools are allowlisted, take typed inputs and cannot run shell
  commands, raw SQL or file access.
- **Prompt injection:** screened at the user's input, at document upload and at retrieval.
  Detection is pattern-based and English-only, so it can be evaded. Permissions are enforced
  in code, so a successful injection can change wording, not access.
- **Answers:** citations, grounding and numeric validation are checked before an answer is
  shown. The output guard blocks other customers' order numbers and secrets.
- **Audit:** an HMAC hash chain makes the log tamper-evident (not tamper-proof). Logs mask
  emails, phone numbers, tokens and card numbers.
- **Privacy:** with the default local model, nothing leaves the machine. The knowledge base
  is readable by every signed-in user, so only shared policy material belongs in it.

These controls reduce risk; they do not make the application immune to attack. See
[SECURITY.md](SECURITY.md) (controls and production checklist),
[THREAT_MODEL.md](docs/THREAT_MODEL.md) (findings, residual risks, dependency audit) and
[DEPLOYMENT.md](docs/DEPLOYMENT.md) (HTTPS, reverse proxy, Docker).

## Limitations

- **Small, synthetic and single-shop.** 8 documents, 12 products, 3 customers. One process
  with SQLite and in-memory rate limits.
- **A 1.7B model.** It refuses some answerable questions and sometimes adds claims the
  sources don't make. Numeric validation blocks unsupported figures. It cannot catch a real
  figure attached to the wrong rule. It also refuses comparisons with a customer's own number,
  such as "is shipping free on 1,200 rupees?".
- **Evaluation limits.** Deterministic scoring misses some semantic errors. Model output
  varies between sessions. The 178-case suite and the development split influenced
  development. The held-out split is 52 queries.
- **English only.** Intent, risk and injection patterns cover English wording.
- **The remote shipping and helpdesk services are a local mock** with fault injection.
- **No document-level permissions** in the knowledge base.
- **Untested:** Docker measurements, machines other than the one above, and a vector-store
  server that accepts connections but never answers.

## Documentation

| Document | Contents |
|---|---|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, request lifecycle, agent graph, policy pipeline, offline sync, failure recovery, decisions |
| [EVALUATION.md](docs/EVALUATION.md) | Datasets, metrics, scoring, final held-out results, experiments and rejected approaches, reproduction |
| [MODEL_EVALUATION.md](docs/MODEL_EVALUATION.md) | Hardware, memory, CPU vs GPU, offline scenarios |
| [PROVIDER_COMPARISON.md](docs/PROVIDER_COMPARISON.md) · [PROVIDERS.md](docs/PROVIDERS.md) | Local and cloud model comparison, provider setup |
| [SECURITY.md](SECURITY.md) · [THREAT_MODEL.md](docs/THREAT_MODEL.md) | Controls, threat model, dependency audit |
| [DEPLOYMENT.md](docs/DEPLOYMENT.md) · [DEMO.md](docs/DEMO.md) | Deployment, Docker, public demo link, walkthrough |
| [OBSERVABILITY.md](docs/OBSERVABILITY.md) · [MCP.md](docs/MCP.md) | Tracing, MCP server |
| [PROJECT_STATUS.md](PROJECT_STATUS.md) | Final status and build history |

## Project structure

```
backend/app/
  agent/        LangGraph graph, intent rules, risk checks, guards, reply templates
  api/          FastAPI routers (auth, chat, orders, tickets, kb, admin, sync, health)
  rag/          ingest, chunking, ONNX embeddings, retrieval, grounded answers, checks
  llm/          provider interface + Ollama, Anthropic and OpenAI clients
  services/     deterministic business rules (eligibility, refunds, priority)
  tools/        allowlisted, permission-checked tools used by the agent
  security/     JWT, roles, rate limiting, audit hash chain, masking, HTTP headers
  sync/         connectivity monitor + outbox worker
  db/, models/, schemas/   SQLAlchemy 2, Alembic migrations, Pydantic schemas
backend/mock_remote/  mock shipping + helpdesk (separate process)
backend/tests/  pytest suite
frontend/       React + TypeScript + Vite + Tailwind
evaluation/     datasets, harnesses, results
data/           sample documents, products, orders (synthetic)
docs/           documentation, screenshots, demo media
scripts/        one-command run, Ollama start, mock remote, benchmarks, screenshots
```

## License

[MIT](LICENSE)
