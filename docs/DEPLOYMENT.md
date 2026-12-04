# Deployment

How to run the assistant as one process (API and web app on the same origin), and how to put
it behind HTTPS. The security reasoning behind each setting is in [SECURITY.md](../SECURITY.md);
this page is the practical version.

## 1. Single-process mode

In development, the API (port 8000) and the Vite dev server (port 5173) run separately. For a
demo or a deployment, FastAPI can serve the built web app itself:

```powershell
cd frontend
npm ci
npm run build                      # writes frontend\dist
cd ..\backend
$env:SERVE_FRONTEND = "true"       # or SERVE_FRONTEND=true in .env
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. What changes, and what doesn't:

- **The API doesn't change.** The web app is only served for `GET`/`HEAD` requests outside
  `/api` that no API route matched. Unknown API paths still return JSON 404s.
- **Files from `frontend/dist` only.** A path that resolves outside that folder is never
  served (tested in `backend/tests/test_web_frontend.py`).
- **Page responses carry a strict CSP header**, including `frame-ancestors 'none'`, which a
  `<meta>` tag cannot set. `X-Frame-Options: DENY` is also sent, as on every response.
- **Caching.** Files under `/assets` (fingerprinted by Vite) are cached for a year. The
  `index.html` page is served with `no-cache`.
- **No CORS setting is needed.** The browser and the API share one origin. Set `CORS_ORIGINS`
  to `[]`, or to the real origin only.
- **A missing build doesn't stop the server.** If `frontend/dist/index.html` doesn't exist,
  the server starts anyway and logs a warning. The API still works.

Ollama must be running for generated answers. If it isn't running, the assistant still works:
it uses rules, quotes the documents word for word and creates tickets (see
[EVALUATION.md](EVALUATION.md), `nollm` mode).

## 2. HTTPS with a reverse proxy

uvicorn serves plain HTTP. Put a reverse proxy in front of it that ends TLS and sets HSTS.
Keep uvicorn bound to `127.0.0.1` so it can only be reached through the proxy.

### Caddy (simplest: automatic certificates)

```caddyfile
support.example.com {
    encode gzip
    header Strict-Transport-Security "max-age=31536000; includeSubDomains"
    reverse_proxy 127.0.0.1:8000
}
```

Caddy sets `X-Forwarded-For` itself.

### nginx

```nginx
server {
    listen 443 ssl;
    http2 on;
    server_name support.example.com;
    ssl_certificate     /etc/ssl/support.crt;
    ssl_certificate_key /etc/ssl/support.key;

    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    client_max_body_size 2m;      # KB uploads: up to 1 MB + overhead; the app enforces its own limits

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;  # a model answer can take several seconds
    }
}
server {
    listen 80;
    server_name support.example.com;
    return 301 https://$host$request_uri;
}
```

### Client addresses (needed for rate limits and lockout)

Rate limits and login lockout are keyed on the client's address. Behind a proxy, every request
comes from the proxy, so uvicorn has to be told to trust the proxy's `X-Forwarded-For` header,
and only that proxy's:

```powershell
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 `
    --proxy-headers --forwarded-allow-ips=127.0.0.1
```

Use the proxy's exact address, **never `*`**. With `*`, any client could claim any address and
get around the rate limits and lockout. The full rules are in
[SECURITY.md, "Reverse proxy"](../SECURITY.md#reverse-proxy).

## 3. Production settings

Set these in `.env` on the server. Never commit `.env`.

| Setting | Value |
|---|---|
| `ENVIRONMENT` | `production`. This hides `/docs` and `/openapi.json`, and the seed script and the mock service refuse to run. |
| `JWT_SECRET_KEY` | A fresh random value: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `AUDIT_HMAC_KEY` | A *different* random value of 32 or more characters. The app won't start in production without it. Store it away from the database backups. |
| `SEED_DEMO_PASSWORD` | Unset. Never seed a production database. |
| `SERVE_FRONTEND` | `true` (after `npm run build`). |
| `CORS_ORIGINS` | `[]`, or the real HTTPS origin only. |
| `RATE_LIMIT_ENABLED` | `true`. |
| `REMOTE_BASE_URL` | The real carrier/helpdesk service over HTTPS, never the mock. |
| `FORWARDED_ALLOW_IPS` | The proxy's address (see above). |

Also on the host:

- Restrict file permissions on `data/` and `.env`.
- Turn on disk encryption (BitLocker); the database holds personal data.
- Keep off-host backups of `data/app.db`.
- Record the audit-chain head regularly (SECURITY.md, "Audit log integrity").
- Run `pip-audit` and `npm audit --omit=dev` before each release.

## 4. Limits of this setup

- **One worker process.** Rate-limit counters live in memory, so they reset on restart and
  are not shared between processes. Running several uvicorn workers would multiply the limits.
- **SQLite with one writer.** That is fine for one shop's support desk, not for many
  concurrent sites.
- **Sized for an 8 GB laptop with a GTX 1650.** About 1.7 GB of VRAM for the model and about
  0.6 GB of RAM for the backend under evaluation load. Other programs on the machine decide
  how much memory is left.
