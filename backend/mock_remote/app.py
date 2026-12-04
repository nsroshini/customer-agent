"""MOCK remote services for offline-first testing: a carrier tracking API and a helpdesk API.

Not part of the product. It stands in for third-party services so that online, offline and
failure behaviour can be demonstrated and tested without internet access.

Run (from backend/):  .venv\\Scripts\\python -m uvicorn mock_remote.app:app --port 8100

Fault injection for demos: POST /_control {"mode": "ok" | "down" | "error" | "slow"}
  down  -> every endpoint returns 503 (like an outage)
  error -> business endpoints return 500, /health stays up (a half-broken service)
  slow  -> business endpoints sleep 5 s (longer than the client timeout)
Stopping the process simulates "no network at all".

The helpdesk honours the Idempotency-Key header: the same key and payload return the same
ticket; the same key with a different payload returns 409. Tickets are written to a JSON file
so idempotency survives a mock restart.
"""

import hashlib
import json
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SHIPMENTS = REPO_ROOT / "data" / "sample_orders" / "remote_shipments.json"
DEFAULT_DATA_DIR = REPO_ROOT / "data" / "mock_remote"


class HelpdeskTicketIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket_number: str = Field(pattern=r"^TKT-[0-9A-F]{8}$")
    category: str = Field(max_length=40)
    priority: Literal["low", "medium", "high", "urgent"]
    summary: str = Field(min_length=1, max_length=4000)
    order_number: str | None = Field(default=None, max_length=20)
    customer_ref: str = Field(max_length=40)
    created_at: str


class ControlIn(BaseModel):
    mode: Literal["ok", "down", "error", "slow"]


def create_app(
    shipments_file: Path = DEFAULT_SHIPMENTS,
    data_dir: Path = DEFAULT_DATA_DIR,
    *,
    slow_seconds: float = 5.0,
) -> FastAPI:
    if os.environ.get("ENVIRONMENT", "").lower() == "production":
        # No authentication and an unauthenticated /_control fault switch: dev and tests only.
        raise RuntimeError("The mock remote service must not run with ENVIRONMENT=production")
    app = FastAPI(title="MOCK remote services (shipping + helpdesk)")
    started = datetime.now(UTC)
    shipments = json.loads(shipments_file.read_text(encoding="utf-8"))["shipments"]
    data_dir.mkdir(parents=True, exist_ok=True)
    store_file = data_dir / "helpdesk_tickets.json"
    lock = threading.Lock()
    state = {"mode": "ok", "requests": 0}
    tickets: dict[str, dict] = (
        json.loads(store_file.read_text(encoding="utf-8")) if store_file.exists() else {}
    )

    def save() -> None:
        tmp = store_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(tickets, indent=1), encoding="utf-8")
        tmp.replace(store_file)  # atomic on the same volume

    @app.middleware("http")
    async def faults(request: Request, call_next):  # noqa: ANN001, ANN202
        path = request.url.path
        if path.startswith("/_control"):
            return await call_next(request)
        state["requests"] += 1
        if state["mode"] == "down":
            return JSONResponse({"detail": "service unavailable"}, status_code=503)
        if path != "/health" and state["mode"] == "error":
            return JSONResponse({"detail": "internal error"}, status_code=500)
        if path != "/health" and state["mode"] == "slow":
            time.sleep(slow_seconds)
        return await call_next(request)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": "mock-remote"}

    @app.get("/shipping/track/{order_number}")
    def track(order_number: str) -> dict:
        s = shipments.get(order_number)
        if s is None:
            raise HTTPException(404, "unknown shipment")

        def ago(days: int | None) -> str | None:
            return None if days is None else (started - timedelta(days=days)).isoformat()

        return {
            "order_number": order_number,
            "carrier": s["carrier"],
            "status": s["status"],
            "shipped_at": ago(s.get("shipped_days_ago")),
            "delivered_at": ago(s.get("delivered_days_ago")),
            "updated_at": datetime.now(UTC).isoformat(),
        }

    @app.post("/helpdesk/tickets")
    def create_ticket(
        body: HelpdeskTicketIn,
        response: Response,
        idempotency_key: str = Header(pattern=r"^[A-Za-z0-9:_-]{8,64}$"),
    ) -> dict:
        fingerprint = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
        with lock:
            existing = tickets.get(idempotency_key)
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise HTTPException(409, "idempotency key reused with different data")
                response.status_code = 200
                return {"remote_id": existing["remote_id"], "created": False}
            remote_id = f"HD-{len(tickets) + 1:05d}"
            tickets[idempotency_key] = {
                "remote_id": remote_id,
                "fingerprint": fingerprint,
                "ticket": body.model_dump(),
                "received_at": datetime.now(UTC).isoformat(),
            }
            save()
        response.status_code = 201
        return {"remote_id": remote_id, "created": True}

    @app.get("/helpdesk/tickets")
    def list_tickets() -> list[dict]:
        return [
            {"remote_id": t["remote_id"], "ticket_number": t["ticket"]["ticket_number"]}
            for t in tickets.values()
        ]

    @app.post("/_control")
    def control(body: ControlIn) -> dict:
        state["mode"] = body.mode
        return {"mode": state["mode"], "requests": state["requests"]}

    @app.get("/_control")
    def control_state() -> dict:
        return {"mode": state["mode"], "requests": state["requests"], "tickets": len(tickets)}

    return app


app = create_app(data_dir=Path(os.environ.get("MOCK_REMOTE_DATA_DIR", DEFAULT_DATA_DIR)))
