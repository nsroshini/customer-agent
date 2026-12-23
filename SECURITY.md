# Security

This is a portfolio project. It runs locally with synthetic data. The controls below reduce risk; they do not make the application immune to attack or to prompt injection. The full threat model, with
the confirmed findings and their fixes, is in [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).

## Reporting a vulnerability

Please open a private GitHub security advisory on this repository instead of a public issue.
Include steps to reproduce. No real customer data is ever used, so please don't send any.

## Security controls

| Area | Control |
|---|---|
| Passwords | Argon2id (pwdlib). 12–128 characters. A failed login takes the same time whether or not the account exists. |
| Sessions | JWT (HS256 allowlist, 30 min expiry, required claims). Logout revokes the token. The role is re-read from the database on every request. |
| Brute force | 5 failures from one address lock **that address** out of the account (15 min), so an attacker cannot lock the owner out. 20 failures from many addresses put the account in **protected mode** (15 min): only addresses that signed in successfully before may try. Every refusal looks and takes the same as a wrong password. Per-IP and per-user rate limits (`app/security/ratelimit.py`). |
| Authorization | Role checks on every staff and admin route. Customers only ever see their own orders, tickets and conversations; another user's order looks like it does not exist. A test sweeps **every** route. |
| Input | Pydantic models with `extra="forbid"`. Request bodies are capped before parsing (64 KiB; 1 MB for KB uploads). |
| Agent | The tool allowlist is the agent's only access to data. Identity comes from the session, never from model output. Refunds and returns are decided by deterministic rules with human approval. Card numbers and secrets are masked before storage. An output guard checks every reply. |
| Knowledge base | Uploads: name allowlist, `.md`/`.txt`, UTF-8, size cap. Hidden text is stripped. Documents with instruction-like content (including look-alike or obfuscated text) are quarantined, and chunks are scanned again at retrieval. |
| Policy answers | Retrieved passages and the question are passed to the model as delimited, escaped data. Generated answers are checked before use: citations, numeric validation (C-v2, every quantity in digits or words with its unit; a customer's figure is never accepted as a store rule), word grounding, yes/no consistency and an injection scan. A failed check declines or quotes the source. These checks reduce the risk of hallucinated answers; they do not remove it. |
| Knowledge-base access | **Shared by design.** Every indexed document can be retrieved for any signed-in user; there is no document-level access control. Index only material that every signed-in user may read. Order, account and ticket data never go into the knowledge base. |
| Model providers | Local Ollama by default: nothing leaves the machine. With `LLM_PROVIDER=anthropic` or `openai`, the provider receives policy questions with up to four document excerpts, and messages that the rules could not classify. It never receives order, account or tool data ([docs/PROVIDERS.md](docs/PROVIDERS.md)). |
| Tracing (optional) | Langfuse tracing is off unless configured, and sends metadata only unless `LANGFUSE_CAPTURE_CONTENT=true` ([docs/OBSERVABILITY.md](docs/OBSERVABILITY.md)). |
| Availability | Without the model, answers come from rules and quoted documents. Without the remote services, order status is served from the database marked as cached, and tickets wait in the outbox. Without the Chroma server (Docker), policy questions say the knowledge base is unavailable, the KB endpoints return 503, and every other function keeps working. |
| Public demo link (optional) | `run_local.ps1 -Public` exposes the app through a temporary Cloudflare quick tunnel while the stack runs. Anyone with the link and the demo password can use the app and the machine's model. It is for invited demos with synthetic data, not a production deployment ([docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#6-a-free-public-demo-link)). |
| Remote services | Short timeouts. Responses are validated (status, carrier name, timestamps, ids); invalid data is treated as an outage. The sync queue is idempotent. |
| Browser | React escaping, no raw HTML. The production build has a strict Content-Security-Policy. The API sends `nosniff`, `DENY` framing, `no-store` and a `default-src 'none'` CSP. CORS lists exact origins, without credentials. |
| Logging and audit | Audit trail for logins, data access, ticket and KB changes, and sync. No passwords, tokens, message text, full emails or IP addresses. Database error messages never include bound values. The audit log is **tamper-evident**: an HMAC hash chain that admins verify on the Audit page (`GET /api/admin/audit-logs/verify`). |
| Secrets | `.env` only (git-ignored). The app refuses to start without a 32+ character `JWT_SECRET_KEY`. |
| Dependencies | `pip-audit` (dev only) for Python and `npm audit` for the frontend. Both report only; upgrades are a deliberate, reviewed step. Open advisories at the 2026-12-22 check: chromadb (its HTTP server, used only in Docker Compose) and orjson (transitive), neither with a fixed version listed. Details are in [THREAT_MODEL.md §7](docs/THREAT_MODEL.md#7-dependency-audit-2026-12-04-re-run-2026-12-22). |

## Production checklist

- [ ] `ENVIRONMENT=production`. This disables `/docs` and `/openapi.json`, and makes the seed script and the mock service refuse to run.
- [ ] A fresh random `JWT_SECRET_KEY` (`python -c "import secrets; print(secrets.token_urlsafe(48))"`).
- [ ] Leave `SEED_DEMO_PASSWORD` unset. Never seed a production database.
- [ ] `CORS_ORIGINS` lists only the real frontend origin.
- [ ] Serve the app over HTTPS behind a reverse proxy that sets HSTS ([docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)). Serve the frontend from the app (`SERVE_FRONTEND=true`): its pages then carry the CSP header with `frame-ancestors 'none'`.
- [ ] Behind a reverse proxy, follow **Reverse proxy** below exactly.
- [ ] **Set a separate `AUDIT_HMAC_KEY`** (32+ random characters, never the same value as `JWT_SECRET_KEY`). In production the app **refuses to start** without it (no JWT-secret fallback). Store it separately from database backups (a backup thief should not also get the key). See **Audit HMAC key** below.
- [ ] Verify the audit chain regularly. Store each reported head (`seq:hash`) outside the server (ticket, email, password manager).
- [ ] Run `pip-audit` and `npm audit --omit=dev` before each release.
- [ ] `REMOTE_BASE_URL` points at the real carrier or helpdesk service (HTTPS), never the mock.
- [ ] Restrict file permissions on `data/` and `.env`. Use disk encryption and back up the DB.
- [ ] Keep `RATE_LIMIT_ENABLED=true`.

## Reverse proxy

Rate limits and login lockout are keyed on the client address that uvicorn reports. Behind a
proxy (nginx, Caddy, IIS, a load balancer) that address is the proxy's, unless uvicorn is told
to trust the proxy's `X-Forwarded-For` header. Then all users would share one address: one
person could exhaust everyone's login limit, and locking "one address" would lock everyone.

1. The proxy must **set or append** `X-Forwarded-For` with the address it received the
   connection from (nginx: `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`).
2. Start uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy address>` (or set
   `FORWARDED_ALLOW_IPS`). List only the proxy's exact address(es). **Never use `*`**: any
   client could then claim to be any address and bypass rate limits and lockout.
3. The backend must not be reachable except through the proxy (bind to `127.0.0.1`, or a
   firewall rule), so nobody can connect directly and present a forged header.
4. uvicorn uses the right-most address in the header that is not a trusted proxy. A client
   cannot inject an earlier, forged entry (tested in `test_audit_chain_and_lockout.py`).

Without a proxy (the default local setup), nothing needs configuring: uvicorn only trusts
`127.0.0.1`/`::1`, and the Vite dev proxy does not add the header.

## Rate-limit responses

A refused request gets HTTP 429 with the fixed body
`{"detail": "Too many requests. Please wait and try again."}` and a `Retry-After` header. The
body is the same for every endpoint, and for login it is the same whether or not the account
exists. The check runs before any password check or database write. The server log records only
which limit was hit, never the address, user or email.

## Audit log integrity: what the hash chain does and does not prove

- **Detects:** edited rows, deleted or reordered rows, and rows forged by someone who has the
  database but not the key (`AUDIT_HMAC_KEY`; see **Audit HMAC key** below).
- **Does not detect on its own:** removal of the newest rows. Compare against a head recorded
  outside the server (the "anchor" field on the Audit page) to catch that.
- **Does not protect against** an attacker who has both the database and the key (for
  example full control of the server): they can rewrite the whole chain. Keep `.env` and
  `data/` readable only by the service account, and keep off-host backups.
- **Short window:** rows written as part of a larger transaction are sealed within the same
  request or by the background worker (≤30 s). Rows added directly to the database file
  before sealing would be sealed as if genuine.
- Users must be **deactivated, never deleted**. Deleting a user nulls `actor_user_id` on their
  audit rows (foreign-key rule) and would show up as tampering.
- Rotating the key: verify first and record the head, then rotate. Older rows will no longer
  verify under the new key. A key-versioned chain is possible future work.

## Audit HMAC key

`AUDIT_HMAC_KEY` signs the audit hash chain and the keyed hashes of login source addresses.
In development and tests, if it is unset, the app falls back to `JWT_SECRET_KEY` so a fresh
checkout works. **With `ENVIRONMENT=production` there is no fallback: the app refuses to
start** when the key is missing or blank, shorter than 32 characters, identical to
`JWT_SECRET_KEY`, or obviously not random (fewer than 10 distinct characters). Key derivation
also refuses the fallback in production on its own, as a second line of defence. The startup
error names the problem but never prints the key (configuration errors in general no longer
echo secret values). Tested in `tests/test_config_audit_key.py`, including real process
startup. Production needs its own key because:

- **Rotation.** Rotating the JWT secret (for example after a suspected leak) would otherwise
  make every existing audit row fail verification and reset all known login sources.
- **Separation.** One leaked secret should not allow both forging sessions and rewriting the
  audit trail.
- **Storage.** The audit key can be kept and backed up apart from the token secret.

Generate it with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Set it
before the first production start. Changing it later has the rotation effects above.

