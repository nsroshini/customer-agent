# Security

This is a portfolio project. It runs locally with synthetic data. The full threat model, with
the confirmed findings and their fixes, is in [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).

## Reporting a vulnerability

Please open a private GitHub security advisory on this repository instead of a public issue.
Include steps to reproduce. No real customer data is ever used, so please don't send any.

## Security controls

| Area | Control |
|---|---|
| Passwords | Argon2id (pwdlib). 12–128 characters. A failed login takes the same time whether or not the account exists. |
| Sessions | JWT (HS256 allowlist, 30 min expiry, required claims). Logout revokes the token. The role is re-read from the database on every request. |
| Brute force | Account lockout after 5 failures (15 min), plus per-IP and per-user rate limits (`app/security/ratelimit.py`). |
| Authorization | Role checks on every staff and admin route. Customers only ever see their own orders, tickets and conversations; another user's order looks like it does not exist. A test sweeps **every** route. |
| Input | Pydantic models with `extra="forbid"`. Request bodies are capped before parsing (64 KiB; 1 MB for KB uploads). |
| Agent | The tool allowlist is the agent's only access to data. Identity comes from the session, never from model output. Refunds and returns are decided by deterministic rules with human approval. Card numbers and secrets are masked before storage. An output guard checks every reply. |
| Knowledge base | Uploads: name allowlist, `.md`/`.txt`, UTF-8, size cap. Hidden text is stripped. Documents with instruction-like content (including look-alike or obfuscated text) are quarantined, and chunks are scanned again at retrieval. |
| Remote services | Short timeouts. Responses are validated (status, carrier name, timestamps, ids); invalid data is treated as an outage. The sync queue is idempotent. |
| Browser | React escaping, no raw HTML. The production build has a strict Content-Security-Policy. The API sends `nosniff`, `DENY` framing, `no-store` and a `default-src 'none'` CSP. CORS lists exact origins, without credentials. |
| Logging and audit | Audit trail for logins, data access, ticket and KB changes, and sync. No passwords, tokens, message text or full emails. Database error messages never include bound values. |
| Secrets | `.env` only (git-ignored). The app refuses to start without a 32+ character `JWT_SECRET_KEY`. |

## Production checklist

- [ ] `ENVIRONMENT=production`. This disables `/docs` and `/openapi.json`, and makes the seed script and the mock service refuse to run.
- [ ] A fresh random `JWT_SECRET_KEY` (`python -c "import secrets; print(secrets.token_urlsafe(48))"`).
- [ ] Leave `SEED_DEMO_PASSWORD` unset. Never seed a production database.
- [ ] `CORS_ORIGINS` lists only the real frontend origin.
- [ ] Serve the frontend over HTTPS. Set HSTS and `frame-ancestors 'none'` on the web server.
- [ ] If behind a reverse proxy, rate-limit there too, or forward a trusted client IP.
- [ ] `REMOTE_BASE_URL` points at the real carrier or helpdesk service (HTTPS), never the mock.
- [ ] Restrict file permissions on `data/` and `.env`. Use disk encryption and back up the DB.
- [ ] Keep `RATE_LIMIT_ENABLED=true`.
