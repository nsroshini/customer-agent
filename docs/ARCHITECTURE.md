# Architecture

How the system is built, how a request flows through it, and why the main decisions were
made. It describes the code as it is in the final release; options that are off by default
are marked as such. Measurements are in [EVALUATION.md](EVALUATION.md) (quality) and
[MODEL_EVALUATION.md](MODEL_EVALUATION.md) (hardware and models).

## 1. Components

```mermaid
flowchart LR
    subgraph Browser
        UI["React + TypeScript SPA<br/>customer · support agent · admin"]
    end
    subgraph Backend["FastAPI process (one per machine)"]
        API["routers: auth · chat · orders · tickets<br/>kb · admin · sync · health"]
        SEC["security: JWT · roles · rate limits<br/>body-size limit · headers · audit chain"]
        AG["LangGraph agent"]
        RAG["RAG: retrieve · generate · validate"]
        SVC["services: eligibility · order access<br/>tickets · tracking"]
        SYNC["sync: connectivity monitor<br/>outbox worker"]
    end
    UI -- "REST + JWT bearer" --> API
    API --> SEC
    API --> AG
    AG --> RAG
    AG --> SVC
    RAG --> EMB["ONNX MiniLM<br/>(in process)"]
    RAG --> CH[("ChromaDB<br/>embedded files, or a server<br/>in Docker Compose")]
    RAG --> LLM["Ollama qwen3:1.7b<br/>(or Claude / OpenAI by setting)"]
    AG --> LLM
    SVC --> DB[("SQLite, WAL<br/>users · orders · tickets<br/>audit log · outbox")]
    SYNC --> DB
    SYNC -. "when online" .-> REM["remote shipping + helpdesk<br/>(local mock)"]
```

- **One backend process.** In demo mode (`SERVE_FRONTEND=true`) it also serves the built
  frontend (`app/web.py`), so the system is that process plus Ollama.
- **Everything core is local.** Ollama, the ONNX embedder, ChromaDB and SQLite all run on the
  same machine. "Offline" means the remote shipping and helpdesk services cannot be reached.
- **ChromaDB has two modes.** Native runs use the embedded `PersistentClient` (files in
  `data/chroma`). Docker Compose runs a Chroma server container that is not published to the
  host (`CHROMA_HOST`).
- **The model is behind an interface.** `ModelProvider` in `app/llm/` has an Ollama
  implementation (default) and optional Claude and OpenAI implementations
  ([PROVIDERS.md](PROVIDERS.md)).

## 2. Request lifecycle

```mermaid
sequenceDiagram
    participant B as Browser
    participant M as Middleware
    participant R as Router
    participant D as Dependencies
    participant A as Agent / service
    participant DB as SQLite
    B->>M: HTTPS request (Authorization: Bearer)
    M->>M: body-size limit (413 before parsing), security headers
    M->>R: route match
    R->>D: get_current_user
    D->>DB: token not revoked? user active? current role
    D-->>R: user (or 401)
    R->>D: role check (403) and per-user rate limit (429)
    R->>A: call with the user's id from the token
    A->>DB: ownership-filtered queries, ticket and outbox writes
    A->>DB: audit row (HMAC hash chain)
    A-->>B: JSON response (generic error text, no stack traces)
```

- **Authentication.**
  - Passwords are hashed with Argon2id (`pwdlib`).
  - Access tokens are HS256 JWTs (PyJWT) with an algorithm allowlist, required claims and a
    `jti`. They expire after 30 minutes by default and are revoked on logout.
  - The role is re-read from the database on every request, so a role change applies at once.
  - Logins are rate-limited per client address. Repeated failures lock the account, using
    per-source lockout plus a protected mode.
- **Authorization.**
  - Every route declares a role: customer, support agent or admin.
  - Customer data is always filtered by the user id in the token, never by a value from the
    request or the model. Another customer's order behaves as if it did not exist.
  - Only staff can see and change tickets. Only admins can manage the knowledge base, the
    sync queue and the audit log.
  - There is **no document-level authorization** in the knowledge base: every indexed
    document can be retrieved by any signed-in user (see §9).
- **Rate limits** are in memory and per process. Chat, knowledge-base questions, tracking
  and uploads are each limited to 20 per minute per user. Exceeding a limit returns 429 with
  `Retry-After`.

## 3. Agent graph (LangGraph)

```mermaid
flowchart TB
    S((start)) --> IG["input_guard<br/>length limits · injection scan · self-harm"]
    IG --> CI["classify_intent<br/>rules → embedding examples → model (JSON schema)"]
    CI --> RK["assess_risk<br/>deterministic patterns"]
    RK -->|"risk escalates<br/>(threats, fraud, takeover,<br/>self-harm, human request)"| ESC["escalate<br/>urgent ticket"]
    RK -->|"yes / no to an open offer"| CF["confirm_ticket · decline_offer"]
    RK -->|policy_question| POL["policy<br/>RAG answer with citations"]
    RK -->|"order status · return ·<br/>refund · cancel"| ORD{"order number?"}
    ORD -->|yes| OA["order_action<br/>ownership check → tool → template"]
    ORD -->|no| AO["ask_order"]
    RK -->|other intents| MISC["product · list_orders · smalltalk<br/>out_of_scope · clarify"]
    ESC & CF & POL & OA & AO & MISC --> OG["output_guard<br/>other customers' order numbers · secrets"]
    OG --> E((end))
```

- **The model is the last resort for intent.** Regex rules and nearest-example matching on
  MiniLM embeddings classify most messages. The model sees only low-confidence messages, and
  never a message that the input guard flagged as an injection attempt.
- **Risk outranks everything.** Self-harm, threats, fraud and account takeover create an
  urgent ticket immediately, even in the middle of another flow. For self-harm, the reply
  gives a helpline.
- **Multi-turn state** is stored with the assistant message, so it survives restarts. That
  state is an order number being waited for, or a ticket offer awaiting yes or no. Ticket
  idempotency keys mean a repeated "yes" never creates a second ticket.

## 4. Policy questions: retrieval, generation and validation

```mermaid
flowchart TB
    Q["customer question"] --> EMB["embed with all-MiniLM-L6-v2<br/>(ONNX Runtime, 384-d)"]
    EMB --> RET{"RAG_RETRIEVAL_MODE"}
    RET -->|"semantic (default)"| SEM["Chroma cosine top-k (k = 4)"]
    RET -.->|"bm25 / hybrid (opt-in)"| HYB["BM25 + semantic lists<br/>reciprocal rank fusion"]
    SEM & HYB --> GATE["evidence gate (cosine only)<br/>score ≥ 0.35 and within 0.15 of the best<br/>drop chunks the injection scan flags"]
    GATE -->|no evidence| REF["decline: 'couldn't find reliable information'<br/>+ offer a person"]
    GATE --> GEN["model: JSON-schema answer<br/>sources in delimited untrusted blocks"]
    GEN -->|"model unavailable,<br/>timeout or invalid output"| FB{"RAG_FALLBACK_MODE"}
    FB -->|"original (default)"| Q1["quote the top passage"]
    FB -.->|"validated (opt-in)"| Q2["quote the first passage that passes<br/>an evidence check, or decline"]
    GEN --> CHK["checks on the generated answer<br/>citations valid · numeric validation (C-v2)<br/>grounding ≥ 0.5 · yes/no consistent · output scan"]
    CHK -->|pass| ANS["answer + cited sources"]
    CHK -->|fail| RES["quote the top passage if it plainly covers<br/>the question, otherwise decline + offer a person"]
```

**Embeddings and the store.**

- The embedder is all-MiniLM-L6-v2, run through ONNX Runtime. There is no PyTorch.
- Documents are Markdown or plain text, split by heading into chunks of up to 120 words.
- Uploaded documents are scanned **before** cleaning. A document with injection patterns,
  hidden HTML, invisible characters, credential requests or links is quarantined and never
  indexed. A quarantined update leaves the previous trusted version in place.

**Retrieval.**

- The default is cosine top-4 from ChromaDB, filtered by the evidence gate shown in the
  diagram.
- The optional `bm25` and `hybrid` modes rank with an in-memory BM25 index (`bm25s`, numpy
  only) built from the Chroma collection. The index is rebuilt whenever the collection
  changes and is swapped in whole.
- In every mode the gate reads cosine scores only: BM25 and RRF scores order candidates and
  never admit evidence.

**Generation.**

- Retrieved passages and the question are escaped and wrapped in `<source>` and `<question>`
  blocks. The system prompt states that their contents are data.
- The model returns `found`, `yes_no`, `answer` and `citations` under a JSON schema, at
  temperature 0, with Qwen3 thinking turned off.

**Validation of a generated answer**, in order. A failure declines, or quotes the source when
it plainly covers the question:

1. **Citations** must point at retrieved passages. Missing citations are inferred from word
   overlap, or the answer is declined.
2. **Numeric validation (C-v2, always on)** checks every quantity in the answer, written in
   digits or in words (`app/rag/numeric_validation.py`):
   - It must be a knowledge-base value with the same unit, an exact conversion stated as
     such, or the customer's own figure tied to the customer's case.
   - A customer's figure is never accepted as a store rule.
   - Calendar days and business days are different units.
   - A bare digit that appears in no retrieved passage is refused (`unsupported_number`); an
     unsupported quantity is refused as `unsupported_quantity`.
   - Known limit: a real knowledge-base value attached to the wrong condition passes. A
     strict-xfail test pins this.
3. **Grounding:** at least half of the answer's content words must appear in the sources or
   the question.
4. **The yes/no field** must agree with the answer's first word.
5. **The answer is scanned** for injection patterns.

The opt-in `citation_check` experiment (`RAG_EXPERIMENTS`) replaces the model's citation list
with the passages that support the answer's claims. It keeps the model's list when no
passage supports a claim; the check is lexical (`app/rag/answer_checks.py`).

#### Numeric validation rules

Every quantity in a generated answer must be one of these:

- **A knowledge-base value:** the same value and unit in a retrieved passage. A range is
  quoted whole, or by one end with a bound word ("up to 7 business days").
- **A derived value:** an exact conversion stated as such ("five weeks is 35 days").
  - Calendar time converts between hours, days and weeks.
  - Months and years convert only to each other.
  - Business days, money in each currency, percentages and counts never convert.
- **The customer's own figure**, repeated to describe the customer's case. It must be:
  - tied to the customer ("you received it five weeks ago", "your 600 INR order"). Naming
    the customer's own case with one determiner and one case noun ("on a 500 rupee order")
    also ties it, but a plural ("on 600 INR orders") describes a rule and is declined;
  - compared correctly with a policy value that the answer states ("35 days exceeds the
    30-day window"). A false comparison, or a verdict that contradicts it, is declined;
  - never stated as a rule ("our return window is five weeks" is declined).

  A yes/no verdict may rest on a customer figure only through such a comparison. A question
  that the injection screen flags contributes no customer figures.

What the check does not do:

- It reads only numbers in digits and in words, with the units listed in the module.
  Anything else counts as unsupported.
- It does not evaluate expressions.
- It knows no store policy.
- It does not check which rule a value belongs to.

The previous digit-only check is kept, for evaluation only, in
`evaluation/phase1e_rejected.py` (`digit_check`) to reproduce historical results.

#### Experiments that were removed

`prompt_v2`, `claim_checks`, `conflict_quote`, `numeric_facts` and `unit_numbers` were tried
in Phase 1E and removed from the application:

- `prompt_v2`'s effect did not reproduce across sessions.
- The claim checks caused too many false refusals.
- `numeric_facts` had no effect.
- `unit_numbers` was superseded by C-v2.

Setting any of these names is refused at startup. Frozen copies in
`evaluation/phase1e_rejected.py` reproduce the reported results.

**Model-unavailable fallback.**

- With the model down or failing, the deterministic fallback answers by quoting a source,
  labelled as a quote.
- `original` (the default) quotes the top passage.
- The opt-in `validated` mode quotes only a passage that passes an evidence check, and
  otherwise declines. The check uses cosine or IDF-weighted term coverage, heading coverage
  for yes/no passages and, in its Phase 1D form, verdict checks.
- `multi_passage` (opt-in) may add a second validated passage for a two-part question.
- No model is involved in the fallback.

## 5. Orders, refunds and escalation

- **Order lookup.**
  - The order number is extracted by regex, never by the model.
  - `order_access` checks that the order belongs to the token's user before anything is
    read.
  - Order status is live from the remote carrier when online, and otherwise served from the
    database labelled "cached as of …".
- **Return and refund eligibility** (`app/services/eligibility.py`) is plain Python:
  - the 30-day window from delivery;
  - final-sale items;
  - order state.
  The reply is a fixed template, so no model can change an amount or a date. The system
  **never issues a refund**: it explains the decision and offers a refund-request ticket that
  staff decide on.
- **Escalation.**
  - Explicit requests for a person, and every high-risk message, create a ticket
    immediately.
  - Delays, eligible returns, warranty cases and unanswerable questions offer a ticket, which
    is created only if the customer agrees.
  - Tickets have a category and a priority; urgent safety and fraud cases go to the top of
    the queue.

## 6. Offline synchronization

```mermaid
sequenceDiagram
    participant A as Agent / staff action
    participant DB as SQLite
    participant W as Outbox worker
    participant R as Remote helpdesk
    A->>DB: ticket + outbox item (one transaction)
    loop every 30 s, while the connectivity monitor says online
        W->>DB: due items
        W->>R: POST with the item's Idempotency-Key
        alt success
            R-->>W: remote id
            W->>DB: mark done, store remote id
        else network error or 5xx
            W->>DB: attempts + 1, exponential backoff
        end
    end
    Note over W,DB: after 8 failed attempts an item is "failed"<br/>and admins can retry it; items are never deleted
```

- **Offline is a normal state.** The connectivity monitor probes the remote service, and
  each result is trusted for 15 seconds. The UI shows the state.
- **Retries are safe.** Every attempt sends the same idempotency key, so a retry after a lost
  response does not duplicate a ticket.
- **Conflicts are surfaced.** When a local offline edit meets a newer remote change, it is
  marked `conflict` and shown to an admin, never silently overwritten.
- **Remote data is validated.** Oversized text, bad identifiers or timestamps without a
  timezone are treated as an outage, and the stored record is kept.

## 7. Audit logging

- **What is audited:** logins, order access, tool calls, ticket changes, admin actions,
  escalations, authorization denials and knowledge-base quarantines.
- **Sanitised details:** emails are masked, and message text and tokens are never stored.
- **Tamper evidence.** Each row is sealed into an HMAC-SHA256 chain (`app/security/audit_chain.py`).
  A row's hash covers its fields, its sequence number and the previous row's hash.
  - The verify endpoint and the Audit page report edited, deleted or reordered rows.
  - Production refuses to start without a separate `AUDIT_HMAC_KEY`.
  - Limits are listed in [SECURITY.md](../SECURITY.md) and the
    [threat model](THREAT_MODEL.md). They include an attacker holding both the database and
    the key, and truncation of the newest rows when there is no external anchor.

## 8. Vector-store failure and recovery

This applies when ChromaDB runs as a server (Docker Compose). The embedded store is a local
file and has no network failure mode.

```mermaid
stateDiagram-v2
    [*] --> NotConnected: backend starts (no connection attempted)
    NotConnected --> Connected: first knowledge-base use succeeds
    NotConnected --> Unavailable: connection refused
    Connected --> Unavailable: connection lost during a query
    Unavailable --> Unavailable: requests within 10 s fail fast (no new attempt)
    Unavailable --> Connected: next use after 10 s reconnects
```

- **Clean signal.** `KnowledgeStore` connects lazily. It reports a network failure (an
  `httpx` transport error anywhere in the exception chain) as `VectorStoreUnavailableError`.
  It never reports an empty result, which would look like "no evidence". Other errors are not
  reported as an outage.
- **Bounded retries.** After a failure, new connection attempts wait 10 seconds
  (`RECONNECT_AFTER_SECONDS`). Requests in between fail immediately, with no infinite
  retries and no long waits. Recovery needs no restart.
- **What users see.**
  - Policy questions get a "knowledge base unavailable" reply that offers a person.
  - Orders, eligibility, tickets, escalation and authorization keep working.
  - The knowledge-base endpoints (`/api/kb/*`) return 503 `Knowledge base unavailable`, with
    no internal details. A failed upload leaves no database row.
- **Health reporting.**
  - `GET /api/health/ready` reports `ok`, or `degraded` with `knowledge_base: unavailable`
    (both 200). A database failure gives `unavailable` (503).
  - Liveness (`/api/health`), which the Docker health check uses, is unaffected, so an
    outage does not restart a working app.
  - The container entrypoint starts the app without indexing when Chroma cannot be reached.
- **Verification.** The behaviour was checked with fault-injection tests
  (`backend/tests/test_vector_store_outage.py`), with a closed port, and with a real local
  Chroma server stopped and restarted (Phase 1F scenario F2). It was **not** verified inside
  Docker (see [MODEL_EVALUATION.md](MODEL_EVALUATION.md)).
- **Known limit.** The Chroma client's HTTP session has no timeout. A server that accepts
  connections but never answers could therefore hang a request; this case was not tested.

## 9. Engineering decisions

| Decision | Why | Trade-off |
|---|---|---|
| **ONNX embeddings** (all-MiniLM-L6-v2 through ONNX Runtime) | The same model and vectors as sentence-transformers, without PyTorch. This saves about 2 GB of disk and 0.5 to 0.8 GB of RAM, which matters on an 8 GB laptop. | A small general-purpose embedder; there is no domain fine-tuning. |
| **Local inference by default** (Ollama) | No paid API, no data leaves the machine, and the system works without internet. A setting switches to Claude or OpenAI. | A 1.7B model is weaker than hosted models: it refuses some answerable questions, so more answers come from quoting. |
| **qwen3:1.7b** | It fits fully in the GTX 1650's 4 GB of VRAM (about 1.7 GB) and runs on the CPU when there is no GPU. On the 178-case suite (2026-12-10), qwen3:4b passed 89.9% against 96.1%, with a median turn of 1,538 ms against 411 ms. The prompt was developed on the smaller model, which may favour it ([EVALUATION.md](EVALUATION.md)). | Wording varies between runs. The model cannot be trusted to compare numbers, so answers whose verdict depends on comparing numbers are not accepted on a number match alone. |
| **Deterministic business rules** | Refund eligibility, ownership, priorities and permissions are code, so the model and a prompt injection cannot change a money or access decision. Tool results are rendered by templates. | Policy changes need code changes, and the rules cover the synthetic store only. |
| **Semantic retrieval as the default** | Hybrid ranked higher on the development split (Hit@1 0.844 against 0.781) but did not improve answers consistently. On the held-out split it ranked lower (0.830 against 0.915) and answered 2 fewer questions correctly with the model on. Semantic retrieval also has no extra index to keep consistent across processes ([EVALUATION.md](EVALUATION.md#final-evaluation-2026-12-22)). | Lexical matches such as exact terms and numbers can rank lower; hybrid stays available as an option. |
| **Experiments stay optional** (`RAG_RETRIEVAL_MODE`, `RAG_FALLBACK_MODE` and its Phase 1D options, `RAG_EXPERIMENTS`) | Their gains were small, inconsistent across model runs, or came with new refusals, and in the final held-out comparison no candidate met the frozen acceptance criteria. Defaults stay the conservative, measured configuration. | More configuration surface. Unknown or rejected experiment names fail at startup. |
| **No additional models or rerankers** | A cross-encoder reranker or a second generator adds RAM, VRAM and latency on an 8 GB machine. Most measured failures were refusals and wording, not ranking. | Ranking quality is capped by MiniLM plus the evidence gate. |
| **Safety over coverage** | When a check fails, the assistant declines and offers a person rather than risk a wrong policy answer. Quoting a source is preferred over an unverified paraphrase. | More refusals and quotes, and fewer fluent answers. |
| **One process, SQLite, in-memory rate limits** | Minimal memory and setup for one shop on one machine. | Not horizontally scalable as is (see [DEPLOYMENT.md](DEPLOYMENT.md)). |

## 10. Data model (SQLite, SQLAlchemy 2.0, Alembic)

Conventions:

- integer primary keys and UTC timestamps;
- **money stored as integer cents**;
- synthetic data only.

| Table | Purpose |
|---|---|
| `users`, `roles`, `revoked_tokens` | accounts, roles (customer, support agent, admin), logout revocation |
| `products`, `orders`, `order_items` | catalogue and orders; only coarse address data is stored |
| `conversations`, `messages` | chat history, with each reply's intent, sources and tools stored for explainability |
| `support_tickets` | tickets, with category, priority, status, assignee, idempotency key and sync state |
| `kb_documents` | what is indexed (hash, chunk count, status, uploader) |
| `audit_logs` | the audit trail and its hash chain |
| `sync_outbox` | the offline queue (status, attempts, next attempt, last error) |

## 11. Code layout

```
backend/app/
  agent/      LangGraph graph, intent rules, risk patterns, guards, reply templates
  api/        FastAPI routers
  core/       settings (pydantic-settings), logging
  db/ models/ schemas/   engine and sessions, SQLAlchemy models, Pydantic schemas
  llm/        ModelProvider interface; Ollama, Claude and OpenAI providers
  rag/        ingest, chunking, ONNX embeddings, store, retrieval, answers,
              numeric validation, citation support, lexical index, safety scans
  security/   tokens, passwords, roles, rate limits, audit chain, masking, HTTP headers
  services/   eligibility, order access, tickets, tracking
  sync/       connectivity monitor and outbox worker
  tools/      allowlisted, permission-checked tools
backend/mock_remote/   mock shipping and helpdesk service (separate process)
evaluation/            datasets, harnesses, scorer, results
frontend/              React, TypeScript, Vite, Tailwind
```
