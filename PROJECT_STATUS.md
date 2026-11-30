# PROJECT_STATUS

**Project:** Offline-First Agentic AI Customer Support System
**Location:** `C:\Users\roshi\customer-support-agent` (confirmed)
**Current phase:** Phase 2 — Database & authentication — **COMPLETE, awaiting approval to start Phase 3**
**Last updated:** 2026-12-04

## Phase 2 results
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

## Phase 1 results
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

## Phase 0 results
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

## Approved decisions (2026-12-04)
1. ✅ **D1:** all-MiniLM-L6-v2 via ONNX Runtime (ChromaDB built-in). No PyTorch / sentence-transformers.
2. ✅ Dependencies: Alembic, pwdlib[argon2], PyJWT, psutil.
3. ✅ Project location `C:\Users\roshi\customer-support-agent`.
4. ✅ Node.js upgraded to the current LTS.

## Dependency list (versions pinned at install time)
**Backend:** fastapi, uvicorn[standard], pydantic, pydantic-settings, sqlalchemy (2.x), alembic, pwdlib[argon2], pyjwt, python-multipart, httpx, langgraph, chromadb, psutil
**Dev/test:** pytest, ruff
**Frontend:** react, react-dom, react-router, typescript, vite, @vitejs/plugin-react, tailwindcss, @tailwindcss/vite
**External:** Ollama, model `qwen3:1.7b` (optional: `qwen3:4b`)

## Roadmap
| Phase | Goal | Status |
|---|---|---|
| 0 | Planning & feasibility | ✅ |
| 1 | Repo structure, venv, FastAPI + health check, Vite/React/TS/Tailwind, .env, SQLite/SQLAlchemy, git | ✅ |
| 2 | DB models + Alembic, seed data, register/login, RBAC, data isolation, tests | ✅ awaiting approval |
| 3 | Install Ollama, test qwen3:1.7b (GPU vs CPU, latency, RAM/VRAM), ModelProvider layer | 📝 |
| 4 | KB docs, ingestion, chunking, ONNX embeddings, ChromaDB, retrieval, grounded answers, citations | 📝 |
| 5 | Tools: product, order, status, return/refund eligibility, tickets (validated and authorized) | 📝 |
| 6 | LangGraph agent: intent, risk, routing, confidence, escalation | 📝 |
| 7 | Frontend: auth, chat, history, orders, tickets, admin dashboard, KB management | 📝 |
| 8 | Offline: connectivity monitor, mock remote service, outbox sync, failure tests | 📝 |
| 9 | Security hardening, injection tests, SECURITY.md, THREAT_MODEL.md | 📝 |
| 10 | 100-question evaluation, RAG/agent/performance metrics | 📝 |
| 11 | README, docs, screenshots, demo, GitHub | 📝 |

## Unresolved issues
- GPU inference via Ollama on the GTX 1650 is unverified (Phase 3).
- Free RAM at idle is low. The app needs ~2 GB free to run comfortably.
- Windows long paths are disabled. This is low risk with the short project path; to be watched during `npm install`.

## Next step
Wait for explicit user approval, then start Phase 3 (install Ollama, test qwen3:1.7b on GPU vs CPU, measure RAM/VRAM/latency, build the ModelProvider layer). Phase 3 downloads ~1.4 GB (model) plus the Ollama installer.
