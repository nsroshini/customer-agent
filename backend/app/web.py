"""Serve the built React app (frontend/dist) from FastAPI: one process, one origin (Phase 11).

Opt-in with SERVE_FRONTEND=true after `npm run build`. The API is unchanged: this only answers
GET/HEAD requests outside /api that no API route matched (via the 404 handler), so unknown API
paths and methods keep their JSON 404/405 responses.
"""

import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

# Same policy as the <meta> tag injected by vite.config.ts, plus frame-ancestors, which only an
# HTTP header can set (clickjacking protection; THREAT_MODEL "hosting server" item).
PAGE_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)


def mount_frontend(app: FastAPI, dist: Path) -> bool:
    root = dist.resolve()
    index = root / "index.html"
    if not index.is_file():
        logger.warning("SERVE_FRONTEND is on but %s is missing; run `npm run build`", index)
        return False

    async def not_found(request: Request, exc: StarletteHTTPException) -> Response:
        path = request.url.path
        if (
            exc.status_code != 404
            or request.method not in ("GET", "HEAD")
            or path == "/api"
            or path.startswith("/api/")
        ):
            return await http_exception_handler(request, exc)
        candidate = (root / path.lstrip("/")).resolve()
        if candidate != root and candidate.is_relative_to(root) and candidate.is_file():
            # Vite fingerprints everything under /assets, so those files never change.
            immutable = candidate.is_relative_to(root / "assets")
            cache = "public, max-age=31536000, immutable" if immutable else "no-cache"
            return FileResponse(candidate, headers={"Cache-Control": cache})
        # Client-side routes (/chat, /orders, ...) all load the single-page app.
        headers = {"Content-Security-Policy": PAGE_CSP, "Cache-Control": "no-cache"}
        return FileResponse(index, headers=headers)

    app.add_exception_handler(StarletteHTTPException, not_found)
    logger.info("Serving the web app from %s", root)
    return True
