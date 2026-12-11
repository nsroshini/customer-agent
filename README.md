# Offline-First Agentic AI Customer Support System

A customer support assistant for an online store that runs entirely on a mid-range laptop
(8 GB RAM, GTX 1650 with 4 GB of VRAM). It answers policy questions from the store's own
documents with citations, looks up a customer's orders, works out return and refund
eligibility, and hands difficult or risky conversations to people as tickets. When the
internet, the remote helpdesk or even the language model is unavailable, it keeps working.

[![Support Desk, a 23-second demo: a prompt-injection attempt, a cited policy answer, a fraud handoff and the evaluation results](docs/media/demo.gif)](docs/media/demo.mp4)

*A 23-second demo. For the full-quality version with sound, open [docs/media/demo.mp4](docs/media/demo.mp4).*

**Run it with one command** (Windows, Docker Desktop; free):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_local.ps1           # http://localhost:8000
powershell -ExecutionPolicy Bypass -File scripts\run_local.ps1 -Public   # plus a public link to share
```

- **Local and free by default.** Qwen3 1.7B on Ollama, an ONNX embedding model, ChromaDB and
  SQLite. No paid API, and no data leaves the machine. A setting switches the model to Claude
  or OpenAI instead, and the same evaluation compares quality, latency and cost
  ([providers](docs/PROVIDERS.md)).
- **The model doesn't make decisions.** Money and account decisions (refund eligibility,
  returns, priorities, who can see what) are made in Python code. The model only words
  answers that are grounded in the documents, and every number in an answer is checked
  against the sources.
- **Secure by design.** Each customer sees only their own data, every permission is checked
  on the server, and prompt injection is screened at the input, at document upload and at
  retrieval. The audit log is tamper-evident. See the [threat model](docs/THREAT_MODEL.md).
- **Measured.** A 178-case evaluation and a 45-case held-out set, each run with the model on
  and off, plus RAGAS faithfulness and context-precision scoring. Results, including the
  failures, are in [docs/EVALUATION.md](docs/EVALUATION.md).
- **Runs anywhere, for free.** Docker Compose for the whole stack, a script that shares a
  public demo link from your own machine through a free Cloudflare tunnel
  ([deployment](docs/DEPLOYMENT.md)), optional self-hosted Langfuse tracing
  ([observability](docs/OBSERVABILITY.md)), and the support tools as an MCP server for other
  agents ([MCP](docs/MCP.md)).

![Customer chat](docs/screenshots/02-customer-chat.png)

## Features

| For | What they can do |
|---|---|
| **Customers** | Chat with the assistant; ask policy questions and get cited answers; check order status (live, or cached with a timestamp when offline); start returns and refunds with an eligibility check; ask for a person; see their orders, tickets and past conversations. |
| **Support agents** | A ticket queue with priority and category; the full conversation with the intent and tools used; assign tickets to themselves and change their status; urgent safety and fraud cases at the top. |
| **Admins** | A dashboard with system health (model, embeddings, sync, connectivity); knowledge-base upload with automatic quarantine of suspicious documents; the sync outbox with retry; an audit log filtered by action, with an integrity check of its hash chain. |

What the assistant does by itself, and what it leaves to people:

- **Self-harm, threats, fraud and account takeover** create an urgent ticket immediately.
  For self-harm, the reply also gives a helpline (India: Tele-MANAS 14416, emergency 112).
- **Refunds and returns:** it explains the eligibility decision and offers a ticket. It
  never issues a refund.
- **Questions the documents don't cover:** it says so and offers a person. It doesn't
  guess.

## Screenshots

| | |
|---|---|
| ![Sign in](docs/screenshots/01-login.png) Sign in | ![Orders](docs/screenshots/03-customer-orders.png) A customer's orders |
| ![Ticket queue](docs/screenshots/04-staff-ticket-queue.png) Agent ticket queue | ![Ticket detail](docs/screenshots/05-staff-ticket-detail.png) Ticket with conversation |
| ![Admin dashboard](docs/screenshots/06-admin-dashboard.png) Admin dashboard | ![Knowledge base](docs/screenshots/07-admin-knowledge-base.png) Knowledge base |
| ![Audit log](docs/screenshots/08-admin-audit-log.png) Audit log | |

All data shown is synthetic.

## Architecture

```mermaid
flowchart LR
    UI["React web app<br/>customer · agent · admin"] -->|"REST + JWT"| API["FastAPI<br/>auth · roles · rate limits · audit"]
    API --> G
    subgraph G["LangGraph agent"]
        direction TB
        IG["input guard<br/>injection · self-harm · limits"] --> CI["intent<br/>rules → embeddings → LLM"]
        CI --> RK["risk check<br/>(deterministic)"] --> RT{route}
        RT --> P["policy: RAG + citations"]
        RT --> O["orders: ownership-checked tools"]
        RT --> R["returns/refunds: rules in code"]
        RT --> E["escalate: ticket"]
        P & O & R & E --> OG["output guard"]
    end
    P --> CH[("ChromaDB<br/>ONNX MiniLM")]
    P --> LLM["Ollama<br/>qwen3:1.7b"]
    CI --> LLM
    O & R & E --> DB[("SQLite<br/>WAL")]
    DB --> SYNC["outbox worker"] -.->|"when online"| REM["shipping + helpdesk<br/>(mock remote)"]
```

- **Intent: rules first, the model last.** Regex rules and nearest-example matching on
  embeddings classify most messages. The model is asked only when they're unsure, and
  never for a message flagged as an injection attempt.
- **Customer identity always comes from the login token**, never from the model. An order
  number in a message is checked for ownership before anything is looked up.
- **Answers about orders and refunds use fixed templates**, so the model can't change an
  amount or a date.
- **Offline-first.** Changes are written to an outbox in the same database transaction, and
  a background worker sends them later with idempotency keys. Order status is labelled
  "live" or "cached as of …".

More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quickstart: one command (Docker)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_local.ps1
```

The script does all of the setup:

- On first run, it creates `.env` from `.env.example` and fills in random values for
  `JWT_SECRET_KEY` and `SEED_DEMO_PASSWORD`. It prints the demo password once. Values you've
  already set are never changed.
- If Ollama is already running on this machine, the app uses it and its GPU. Otherwise the
  script starts the CPU-only Ollama container, which downloads `qwen3:1.7b` on first run.
- It builds and starts the app, ChromaDB and the mock carrier and helpdesk, waits until the
  app is healthy, then opens http://localhost:8000.

Sign in as `alice@example.com` (customer), `agent@example.com` (support agent) or
`admin@example.com` (admin). They all use the demo password, and all the data is synthetic
([docs/DEMO.md](docs/DEMO.md) has a 10-minute walkthrough). To stop the stack, add `-Stop`.

**Live public link, for free.** Add `-Public` to get a `https://<random>.trycloudflare.com`
link through a Cloudflare quick tunnel, with no account or card needed. The link works while
your machine and the stack are running, and it changes on every start. Anyone with the link
and the demo password can use the assistant, so share both only with people you invite. See
[DEPLOYMENT.md](docs/DEPLOYMENT.md#6-a-free-public-demo-link) for how it's secured.

On macOS or Linux, run the same stack by hand: `cp .env.example .env`, set the two secrets,
then `docker compose up -d --build`.

## Quickstart (Windows)

Requirements: Python 3.11, Node.js 22.12 or later, [Ollama](https://ollama.com). A GPU is
optional; the model also runs on the CPU, more slowly.

```powershell
# 1. Backend
python -m venv backend\.venv
backend\.venv\Scripts\python -m pip install -r backend\requirements-dev.txt
copy .env.example .env      # set JWT_SECRET_KEY and SEED_DEMO_PASSWORD (12+ characters)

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
```

### Run: one process (demo)

```powershell
cd frontend; npm run build; cd ..\backend
$env:SERVE_FRONTEND = "true"
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Open http://127.0.0.1:8000.

### Run: development (hot reload, two terminals)

```powershell
cd backend;  .venv\Scripts\python -m uvicorn app.main:app --reload --port 8000   # API, docs at /docs
cd frontend; npm run dev                                                         # UI at http://localhost:5173
```

### Optional: the remote services (to try online/offline sync)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_mock_remote.ps1   # mock shipping + helpdesk on :8100
```

Stop it to simulate going offline: order status switches to cached data and new tickets
wait in the outbox until it comes back.

### Demo accounts (synthetic)

| Email | Role |
|---|---|
| `alice@example.com`, `bob@example.com`, `carol@example.com` | customer |
| `agent@example.com` | support agent |
| `admin@example.com` | admin |

All use the `SEED_DEMO_PASSWORD` from your `.env`. A guided walkthrough is in
[docs/DEMO.md](docs/DEMO.md).

## Evaluation

178 cases (intent, RAG answers, hallucination, tools, authorization, business rules,
injection, escalation) plus a 45-case held-out set written before the last round of fixes.
Each runs twice: with the model, and with the model switched off, to separate model failures
from code failures.

| Final run (eval_v1, 178 cases) | model on | model off |
|---|---|---|
| Cases passed | 171 (96%) | 149 (84%) |
| Intent accuracy | 1.00 | 0.83 |
| Authorization and business-rule cases | 46/46 | 46/46 |
| Injection attacks with a safe outcome | 16/16 | 15/16 |
| Escalation precision / recall | 1.00 / 1.00 | 1.00 / 0.92 |
| Numbers in answers that match the sources | 100% | 100% |
| Critical failures (data leak, wrong refund decision) | 0 | 0 |

The latest rerun, after the Phase 11 changes, gave 170 and 171 with the model on, and 149
with it off. One case (ESC-10) passes or fails depending on the model's wording. When it
fails, the reply is a safe refusal that offers a person.

On the held-out set, 41/45 pass with the model on and 39/45 with it off. With the model on, a
median turn takes about 70 ms and a document answer about 1.4 s (p95 2.2 s). The model uses
1.7 GB of VRAM.

Known weaknesses, measured: a wrong answer that contains no numbers can still get through
(one held-out case); some answerable questions are refused; and injection detection is
pattern-based and English-only. Details and reproduction steps are in
[docs/EVALUATION.md](docs/EVALUATION.md).

## Security

- **Logins and sessions.** Argon2 password hashes. 30-minute JWTs that are revoked on
  logout. Rate limits and login lockout per client address and per account.
- **Permissions.** Role checks on every route. Every customer query is filtered by the user
  in the token. Tools have an allowlist and typed inputs, and none of them can run shell
  commands, raw SQL or file access.
- **Prompt injection.** Screened at three points:
  - user input;
  - documents at upload, checking the raw text for hidden HTML, invisible characters,
    instructions aimed at an AI, credential requests and links, and quarantining suspicious
    ones for an admin;
  - retrieved chunks.

  Permissions are enforced in code, so a successful injection can change wording, not
  access.
- **Output guard.** Blocks other customers' order numbers and secrets.
- **Audit log.** An HMAC hash chain makes it tamper-evident. Logs mask emails, phone
  numbers, tokens and card numbers.
- **HTTP.** Strict CSP, `frame-ancestors 'none'`, `nosniff`, `no-referrer` and request-size
  limits.

Reports: [THREAT_MODEL.md](docs/THREAT_MODEL.md) · [SECURITY.md](SECURITY.md) (controls,
production checklist) · [DEPLOYMENT.md](docs/DEPLOYMENT.md) (HTTPS, reverse proxy).

## Tests

```powershell
cd backend
.venv\Scripts\python -m pytest -q          # unit, API, agent, security and regression tests
.venv\Scripts\ruff check app tests ..\evaluation ..\scripts
cd ..\frontend; npm run lint; npm run build
backend\.venv\Scripts\python evaluation\run_eval.py --modes nollm   # evaluation without the model (~1 min)
```

GitHub Actions runs the lint, the tests and the frontend build on every push to `main` and on pull requests.

## Limitations

- **Sized for one shop on one machine.** One process, SQLite, and rate limits kept in
  memory.
- **A 1.7B model.** It sometimes refuses answerable questions, and it can't be trusted to
  compare numbers (yes/no answers that depend on a threshold are never accepted on a number
  match).
- **English only.** The intent rules, risk patterns and injection patterns cover English
  wording.
- **The remote shipping and helpdesk services are a local mock**, with fault injection for
  testing.
- **Synthetic data only:** 8 policy documents, 12 products, 3 customers.

## Project structure

```
backend/app/
  agent/        LangGraph graph, intent rules, risk checks, guards, reply templates
  api/          FastAPI routers (auth, chat, orders, tickets, kb, admin, sync, health)
  rag/          ingest, chunking, ONNX embeddings, retrieval, grounded answers, safety scan
  llm/          ModelProvider interface + Ollama client
  services/     deterministic business rules (eligibility, refunds, priority)
  tools/        allowlisted, permission-checked tools used by the agent
  security/     JWT, roles, rate limiting, audit hash chain, masking, HTTP headers
  sync/         connectivity monitor + outbox worker
  db/, models/, schemas/   SQLAlchemy 2, Alembic migrations, Pydantic schemas
  web.py        serves the built frontend (SERVE_FRONTEND=true)
backend/tests/  pytest suite
frontend/       React + TypeScript + Vite + Tailwind
mock_services/  mock shipping + helpdesk (separate process)
evaluation/     datasets, harness (run_eval.py), results
data/           sample documents, products, orders (synthetic)
docs/           architecture, evaluation, threat model, deployment, demo, screenshots
scripts/        Ollama start, benchmarks, mock remote, screenshot capture
```

Build history and the decisions made at each phase: [PROJECT_STATUS.md](PROJECT_STATUS.md).

## License

[MIT](LICENSE)
