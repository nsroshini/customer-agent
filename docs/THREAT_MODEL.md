# Threat Model — Offline-First Agentic AI Customer Support System

Phase 9 review, 2026-12-04. Scope: the backend (FastAPI), the agent and RAG pipeline, the
React frontend, the offline sync queue, and the development mock of the remote services.
Every finding below was confirmed by a test or experiment before it was fixed. Each fix has a
regression test in `backend/tests/test_security_hardening.py` (or `test_offline_sync.py`).

## 1. System and trust boundaries

```
 Browser (React SPA)  ──HTTPS in prod──▶  FastAPI backend ──▶ SQLite (orders, users, tickets,
   token in sessionStorage                │   │                audit log, sync queue)
                                          │   ├──▶ Ollama (local LLM, 127.0.0.1)
                                          │   ├──▶ ChromaDB + ONNX embeddings (local files)
                                          │   └──▶ Remote carrier + helpdesk (HTTP; mock in dev)
                                          └── background sync worker (same process)
```

| Boundary | What crosses it | Trust |
|---|---|---|
| Browser → API | every request body, header, path and query value | **untrusted** |
| Customer → agent | chat messages (may contain prompt injection) | **untrusted** |
| KB documents → model | retrieved chunks (admin uploads may be poisoned) | **untrusted data** |
| LLM → user | generated text | **untrusted** (checked by guards before it leaves) |
| Remote services → backend | tracking data, helpdesk ids | **untrusted** |
| Backend → remote | ticket payloads (opaque customer ref, no email) | data minimised |

## 2. Assets

1. Customer personal data: names, emails, addresses, orders, chat transcripts.
2. Account credentials and access tokens.
3. Integrity of financial decisions: refunds and returns are decided by deterministic code
   with human approval, never by the LLM.
4. Audit log (who accessed or changed what).
5. Knowledge-base integrity (answers customers rely on).
6. Availability on modest hardware (8 GB RAM; GPU used by the LLM).

## 3. Actors

| Actor | Capabilities assumed |
|---|---|
| Anonymous internet client | can reach the API, script requests, send any bytes |
| Malicious customer | valid customer account; tries to read others' data, abuse the agent |
| Curious or compromised support agent | staff account; must not reach admin functions |
| Malicious document author | gets text into an admin's upload (social engineering) |
| Compromised or faulty remote service | returns arbitrary or oversized data, errors, timeouts |
| Local OS user | file-system access to the DB and `.env` (out of scope: the host must be trusted) |

## 4. Attack surfaces reviewed (STRIDE summary)

| # | Surface | Threats considered | Result |
|---|---|---|---|
| 1 | Authentication and sessions | brute force, password spraying, user enumeration, token forgery (`alg: none`, key confusion), replay after logout, stale role in token | JWT algorithm allowlist, required claims, revocation list, role re-read from DB each request, Argon2id with timing equalisation, account lockout. **Found F2** (no rate limiting). |
| 2 | RBAC and data isolation | IDOR on orders, tickets, conversations; customer → staff → admin escalation | Ownership enforced in `order_access` and queries; another user's order looks non-existent. New sweep: **every** non-public route returns 401 without a valid token, 403 for customers on staff/admin routes, and 403 for agents on admin routes. No findings. |
| 3 | XSS, CSRF, injection | stored XSS via chat, tickets, KB or carrier names; CSRF; SQL injection; mass assignment | React escapes all text; no `dangerouslySetInnerHTML`; script-in-chat probe not executed (Phase 7). CSRF is not applicable (bearer header, no cookies). ORM only; the LIKE pattern is escaped; `extra="forbid"` on every request model. **Added a CSP** to the production build. **Found F1** (unbounded bodies). |
| 4 | Prompt injection and poisoned KB | instruction override in chat or documents, hidden text, data exfiltration through the model | Layered defences (scan on ingest, scan on retrieval, delimited prompts, output guard, permissions in code). **Found F3** (obfuscation bypasses the scanner). |
| 5 | File upload | path traversal, dot-files, wrong type, binary, oversized, poisoned content | Name allowlist, `.md`/`.txt` only, UTF-8 only, 1 MB cap, quarantine on injection patterns, staging directory. Windows reserved names (`CON.md`) tested: stored as ordinary files on Windows 11. Large bodies were parsed before authentication: **covered by F1**. |
| 6 | API authorization, rate limits, errors | DoS, credential stuffing, stack traces, information leaks | Generic error messages; no stack traces to clients. **Found F2, F7, F9.** |
| 7 | Database access | SQL injection, parameter leaks in logs, unsafe migrations | ORM only. **Found F5** (bound values in exception text). |
| 8 | Audit log and sensitive data | passwords, tokens or message text in logs or the audit trail | Audit details are sanitised (masked email, no message text, no tokens); tests from Phases 2, 6 and 7 still pass. **F5** closed a log path. Tamper-evidence: see residual risks. |
| 9 | Sync queue and tracking endpoint | duplicate or forged tickets, queue tampering, oversized remote data, abuse of live lookups | Queue only written by server code; idempotency keys; admin-only control; tracking ownership-checked. **Found F4** and a usability issue **F10**; tracking is now rate-limited (F2). |
| 10 | Production configuration and mock isolation | dev defaults in prod, demo data, exposed docs, mock fault switch | Docs were off in prod. **Found F6, F7, F8.** |

## 5. Findings and fixes

| ID | Severity | Finding (evidence) | Fix |
|---|---|---|---|
| F1 | Medium | **No request size limit.** An unauthenticated 20 MB JSON body to `/api/auth/login` was read and parsed in full (422 after parsing). FastAPI parses bodies before authentication runs, so anyone could make the server buffer and parse arbitrarily large bodies. | `BodySizeLimitMiddleware`: 64 KiB default, 1 MB + 64 KiB for KB uploads. Checks Content-Length and counts streamed (chunked) bytes. Returns 413 before any parsing. |
| F2 | Medium | **No rate limiting.** 40 failed logins across 40 accounts from one client were all processed (password spraying bypasses per-account lockout; each attempt costs an Argon2 hash). Chat (LLM/GPU time), registration and live carrier lookups were also unlimited. | In-memory sliding-window limiter with bounded memory (no dependency). Per IP: login 10/min, register 5/h. Per user: chat, KB ask, tracking, upload 20/min; sync run 10/min. Returns 429 with `Retry-After`. Lockout still applies. |
| F3 | Medium | **Injection scanner bypass.** Cyrillic/Greek look-alike letters, an invisible soft hyphen, and spaced-out letters ("I g n o r e") all evaded every pattern, so a poisoned document would be indexed instead of quarantined. | `clean_text` removes all Unicode format characters (soft hyphen, tag characters, bidi marks). `scan_for_injection` also scans a look-alike-folded and a de-spaced variant. Shipped KB and ordinary messages (including Russian text) are still not flagged. |
| F4 | Low | **Remote data not validated.** A 100 KB carrier name containing `<script>` and a timezone-less date in 2099 were accepted and would be stored (SQLite does not enforce `String(50)`). | Carrier: ≤50 chars, plain characters only. Timestamps must carry a timezone and not be in the future. Helpdesk ids must match `^[A-Za-z0-9_-]{1,64}$`. Invalid data is treated as an outage, so the stored record is kept. |
| F5 | Low | **Bound values in DB error text.** An IntegrityError message contained the password hash being inserted; any `logger.exception` on a DB error would write such values (emails, chat text) to logs. | `create_engine(..., hide_parameters=True)`. |
| F6 | Medium | **Seed script had no production guard.** `python -m app.db.seed --reset` deletes every user, order, ticket and audit record, and the demo accounts share one known password. | Refuses (exit code 2) when `ENVIRONMENT=production`. |
| F7 | Low | **OpenAPI schema published in production.** `/docs` was disabled, but `/openapi.json` still mapped every endpoint. | `openapi_url=None` in production. |
| F8 | Low | **Mock service not isolated by configuration.** It has no authentication and an unauthenticated `/_control` fault switch. | The mock refuses to start with `ENVIRONMENT=production`. A test asserts the product app has no mock routes and never imports `mock_remote`. |
| F9 | Low | **No security or caching headers.** Responses with personal data carried no `Cache-Control`; no `nosniff` or frame protection. CORS allowed credentials that are never used. | Security headers on every response; `no-store` and `default-src 'none'` CSP on `/api/*`; CORS `allow_credentials=False`. |
| F10 | Low (usability) | Found in the browser walkthrough: after a helpdesk 500, the admin's **Sync now** reported "offline" for up to 15 s, even once the service was fixed. | Admin "Sync now" forces a fresh connectivity probe (still rate-limited). |
| — | Hardening | The token in `sessionStorage` is readable by any script that runs on the page (Phase 7 open item). | Production build ships a strict CSP (`script-src 'self'`, `connect-src 'self'`, `object-src 'none'`, `base-uri 'none'`). Verified in the browser: an injected inline script is blocked, and the app has no CSP violations. |

## 5b. Approved follow-ups (Phase 9 decisions)

| Decision | Implementation |
|---|---|
| Keep the token in sessionStorage with a strict CSP | Unchanged; XSS token theft remains a documented residual risk (below). |
| Dependency audit | `pip-audit` 2.10.1 added to `requirements-dev.txt` (dev only, report only). Results are in §7. |
| Tamper-evident audit log | HMAC-SHA256 hash chain (`app/security/audit_chain.py`). Verify endpoint and Audit-page button; anchors for truncation. Limitations in SECURITY.md. |
| Rate limits | As proposed: login 10/min/IP, register 5/h/IP, chat, KB ask, tracking and upload 20/min/user, sync 10/min. |
| Lockout DoS | Per-source lockout plus account "protected mode" (known sources only). Refusals identical to a wrong password; sources stored as keyed hashes, never raw IPs. |
| Reverse-proxy IPs | Requirements in SECURITY.md "Reverse proxy". uvicorn's trusted-proxy behaviour is pinned by a test. |
| Rate-limit responses | Fixed generic 429 body and `Retry-After`. Checked before any account lookup; no address or user in logs. Tested. |

## 6. Residual risks and limitations

- **Token theft via XSS (accepted risk).** The access token is in `sessionStorage`. If an XSS bug were ever introduced and a script managed to run despite the CSP, it could read the token and act as the user until the token expires (≤30 min) or the user logs out (revocation). Mitigations: React escaping, no HTML sinks, strict CSP (`script-src 'self'`, `connect-src 'self'`, so a stolen token cannot be sent to another origin by `fetch` or image requests). Not mitigated: an attacker-controlled script could still use the token against this same origin, or leak it by navigating the page to another site (CSP does not restrict navigation). Moving to httpOnly cookies plus CSRF tokens was considered and deferred by decision.
- **Rate limiting is per process and in memory.**
  - It resets on restart.
  - Behind a reverse proxy, all clients share one IP, so the proxy must forward a trusted client address or rate-limit itself ([DEPLOYMENT.md](DEPLOYMENT.md), "Client addresses").
  - **Lockout (mitigated).** An attacker can no longer lock the owner out from their own address. Remaining: during protected mode (after 20 failures from many addresses), the owner cannot sign in from a **new** address for 15 minutes. There is no self-service unlock (e.g. an email link) yet.
- **Registration reveals whether an email exists** (409). This is a documented trade-off; a real store would verify by email.
- **Prompt-injection detection is pattern-based.** It cannot catch paraphrases, other languages or new encodings. The design does not rely on it: tools enforce permissions in code, money decisions are deterministic, and the output guard blocks foreign order numbers and secrets. A successful injection can change wording only.
- **Audit log tamper evidence has limits:** an attacker with both the database and the key can rewrite the chain (production refuses to start without a separate, valid `AUDIT_HMAC_KEY`, so one leaked JWT secret does not also give the audit key); removing the newest rows needs an external anchor to detect; there is a short unsealed window. Keep restrictive permissions on `data/` and `.env`, plus off-host backups (SECURITY.md).
- **No encryption at rest.** The SQLite file holds personal data; use full-disk encryption (BitLocker) on the host.
- **Validation errors (422) echo submitted values to the same client**, for example a too-short password at registration. Nothing goes to other users or to logs.
- **The mock's production guard reads the process environment**, not `.env`.
- **Dependencies:** see §7. chromadb carries four advisories that do not apply to how it is used here (no fix version yet). setuptools was upgraded to 84.2.1 by approval, which cleared its advisories; nothing else was upgraded.
- **HTTPS and HSTS** must come from the reverse proxy; [DEPLOYMENT.md](DEPLOYMENT.md) gives Caddy and nginx examples. The dev servers use HTTP on localhost. `frame-ancestors 'none'` is now sent by the app itself on page responses when it serves the frontend (`SERVE_FRONTEND=true`, `app/web.py`), in addition to `X-Frame-Options: DENY` on every response. In the two-server development setup, the Vite dev server sends neither header.

## 7. Dependency audit (2026-12-04)

`pip-audit` 2.10.1 over the whole backend environment (136 packages, including transitive) and
`npm audit --omit=dev` for the frontend. Nothing was upgraded automatically.

| Package | Advisories | Applies here? | Action |
|---|---|---|---|
| chromadb 1.5.9 | CVE-2026-45829, CVE-2026-45830, CVE-2026-45831, CVE-2026-45833 | **No.** All four are in Chroma's HTTP server (`/api/v2` endpoints and its RBAC authorization provider), including remote code execution through `trust_remote_code` embedding functions. This project only uses the embedded `PersistentClient` with its own ONNX embedder. No Chroma server runs, no Chroma auth provider is configured, and `trust_remote_code` is never used. | No fixed version exists yet. Re-check on each release. Never run `chroma run` / the Chroma server with this data. |
| setuptools 65.5.0 | CVE-2022-40897, CVE-2024-6345, CVE-2025-47273, CVE-2026-59890, GHSA-xmj3-9gf7-h52w | **Not at runtime.** It is the copy bundled with the Python 3.11 venv. The app never imports it; the issues are in packaging-time code (`package_index` downloads, wheel-to-egg install, sdist manifests). Risk exists only when building or installing untrusted packages. | **Resolved:** upgraded to 84.2.1 (approved; pinned in `requirements-dev.txt`). A re-run of `pip-audit` no longer reports it. |
| frontend (npm) | none | — | — |

