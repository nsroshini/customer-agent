"""FastAPI application entry point.

Run from the backend/ folder (add SERVE_FRONTEND=true to also serve the built web app):
    .venv\\Scripts\\python -m uvicorn app.main:app --reload --port 8000
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import admin, auth, chat, dashboard, health, kb, orders, sync, tickets
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.integrations.remote import get_remote_services
from app.observability import get_tracer
from app.rag.store import VectorStoreUnavailableError
from app.security.http import BodySizeLimitMiddleware, SecurityHeadersMiddleware
from app.sync.worker import SyncWorker
from app.web import mount_frontend


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    worker = None
    if settings.sync_worker_enabled:
        worker = SyncWorker(get_remote_services(), settings.sync_interval_seconds)
        worker.start()
    yield
    if worker is not None:
        worker.stop()
    get_tracer().flush()  # send buffered traces (no-op when tracing is off)


async def _knowledge_base_unavailable(_request: Request, _exc: Exception) -> JSONResponse:
    # Same answer as a missing embedding model (app.api.kb); no infrastructure details.
    return JSONResponse(
        {"detail": "Knowledge base unavailable"}, status_code=status.HTTP_503_SERVICE_UNAVAILABLE
    )


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title=settings.app_name,
        # Interactive API docs only outside production.
        docs_url=None if settings.environment == "production" else "/docs",
        # The schema maps every endpoint: not published in production either.
        openapi_url=None if settings.environment == "production" else "/openapi.json",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,  # bearer tokens only, no cookies: credentials are never needed
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    # Oversized bodies are refused before anything (CORS, routing, FastAPI) parses them.
    app.add_middleware(
        BodySizeLimitMiddleware,
        default_limit=settings.max_request_bytes,
        path_limits={"/api/admin/kb/documents": settings.kb_max_file_bytes + 65_536},
    )
    # Added last = outermost, so every response (including the 413 above) gets the headers.
    app.add_middleware(SecurityHeadersMiddleware)
    for module in (health, auth, orders, admin, dashboard, kb, chat, tickets, sync):
        app.include_router(module.router)
    # A Chroma server outage on a knowledge-base endpoint (chat handles it in the agent).
    app.add_exception_handler(VectorStoreUnavailableError, _knowledge_base_unavailable)
    if settings.serve_frontend:
        mount_frontend(app, settings.frontend_dist_dir)
    return app


app = create_app()
