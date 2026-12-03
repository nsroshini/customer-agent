"""FastAPI application entry point.

Run from the backend/ folder:
    .venv\\Scripts\\python -m uvicorn app.main:app --reload --port 8000
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import admin, auth, chat, dashboard, health, kb, orders, sync, tickets
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.integrations.remote import get_remote_services
from app.sync.worker import SyncWorker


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


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title=settings.app_name,
        # Interactive API docs only outside production.
        docs_url=None if settings.environment == "production" else "/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    for module in (health, auth, orders, admin, dashboard, kb, chat, tickets, sync):
        app.include_router(module.router)
    return app


app = create_app()
