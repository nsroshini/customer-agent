"""Clients for the remote shipping and helpdesk services, plus a connectivity monitor.

Design for low CPU and memory:
- one shared httpx.Client (connection pool), short timeouts;
- connectivity is probed at most once per `connectivity_ttl_seconds`; real calls also update
  it (a failed call marks us offline immediately, so later calls fail fast without network I/O).

Error classes tell the sync queue what to do:
- RemoteUnavailableError: network down, timeout, 5xx -> retry later
- RemoteConflictError: 409 (same idempotency key, different data) -> needs a human
- RemoteRejectedError: other 4xx (bad request) -> will never succeed, keep for review
"""

import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

import httpx

from app.core.config import get_settings
from app.models.types import OrderStatus

logger = logging.getLogger(__name__)


class RemoteError(Exception):
    retryable = False


class RemoteUnavailableError(RemoteError):
    retryable = True


class RemoteRejectedError(RemoteError):
    pass


class RemoteConflictError(RemoteError):
    pass


class ConnectivityMonitor:
    """Thread-safe online/offline state with a cached probe of the remote /health endpoint."""

    def __init__(self, http: httpx.Client, *, ttl_seconds: float, clock=time.monotonic) -> None:  # noqa: ANN001
        self._http = http
        self._ttl = ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._online: bool | None = None  # None = not checked yet
        self._checked_at: float | None = None
        self.last_change: datetime | None = None

    def _set(self, online: bool) -> None:
        with self._lock:
            if online != self._online:
                logger.info("connectivity: %s", "ONLINE" if online else "OFFLINE")
                self.last_change = datetime.now().astimezone()
            self._online = online
            self._checked_at = self._clock()

    def record_success(self) -> None:
        self._set(True)

    def record_failure(self) -> None:
        self._set(False)

    def is_online(self, *, force: bool = False) -> bool:
        """Cached result within the TTL; `force=True` probes now (explicit admin actions)."""
        with self._lock:
            fresh = self._checked_at is not None and self._clock() - self._checked_at < self._ttl
            cached = self._online
        if fresh and cached is not None and not force:
            return cached
        try:
            ok = self._http.get("/health", timeout=1.0).status_code == 200
        except httpx.HTTPError:
            ok = False
        self._set(ok)
        return ok

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "online": self._online,
                "last_change": self.last_change.isoformat() if self.last_change else None,
            }


@dataclass(frozen=True)
class RemoteTracking:
    status: OrderStatus
    carrier: str | None
    shipped_at: datetime | None
    delivered_at: datetime | None
    updated_at: datetime


# Statuses a carrier can report; anything else from the remote side is rejected.
CARRIER_STATUSES = {
    OrderStatus.SHIPPED,
    OrderStatus.OUT_FOR_DELIVERY,
    OrderStatus.DELIVERED,
    OrderStatus.RETURNED,
}


# Remote responses are untrusted (Phase 9): bounded, plain values only. Anything else is
# treated like an outage, so our stored record is kept.
_CARRIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .&'-]{0,49}$")
_REMOTE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_CLOCK_SKEW = timedelta(hours=1)


def _dt(value: Any) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)  # TypeError/ValueError -> invalid response
    if parsed.tzinfo is None:
        raise ValueError("timestamp without timezone")
    if parsed > datetime.now(UTC) + _CLOCK_SKEW:
        raise ValueError("timestamp in the future")
    return parsed


def _carrier(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _CARRIER.fullmatch(value):
        raise ValueError("invalid carrier")
    return value


class RemoteServices:
    def __init__(self, http: httpx.Client, monitor: ConnectivityMonitor) -> None:
        self.http = http
        self.monitor = monitor

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        if not self.monitor.is_online():
            raise RemoteUnavailableError("offline")
        try:
            response = self.http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            self.monitor.record_failure()
            raise RemoteUnavailableError(type(exc).__name__) from None
        if response.status_code >= 500:
            self.monitor.record_failure()
            raise RemoteUnavailableError(f"HTTP {response.status_code}")
        self.monitor.record_success()
        if response.status_code == 409:
            raise RemoteConflictError("HTTP 409")
        if response.status_code >= 400 and response.status_code != 404:
            raise RemoteRejectedError(f"HTTP {response.status_code}")
        return response

    def track(self, order_number: str) -> RemoteTracking | None:
        """Live carrier status, or None if the carrier does not know the order."""
        response = self._request("GET", f"/shipping/track/{order_number}")
        if response.status_code == 404:
            return None
        try:
            data = response.json()
            status = OrderStatus(data["status"])
            if status not in CARRIER_STATUSES:
                raise ValueError(status)
            return RemoteTracking(
                status=status,
                carrier=_carrier(data.get("carrier")),
                shipped_at=_dt(data.get("shipped_at")),
                delivered_at=_dt(data.get("delivered_at")),
                updated_at=_dt(data["updated_at"]) or datetime.now().astimezone(),
            )
        except (ValueError, KeyError, TypeError):
            # Never trust malformed remote data: treat it like an outage, keep our record.
            raise RemoteUnavailableError("invalid tracking response") from None

    def create_helpdesk_ticket(self, payload: dict[str, Any], idempotency_key: str) -> str:
        response = self._request(
            "POST", "/helpdesk/tickets", json=payload, headers={"Idempotency-Key": idempotency_key}
        )
        if response.status_code == 404:
            raise RemoteRejectedError("HTTP 404")
        try:
            remote_id = (response.json() or {}).get("remote_id")
        except (ValueError, AttributeError):
            remote_id = None
        if not isinstance(remote_id, str) or not _REMOTE_ID.fullmatch(remote_id):
            raise RemoteUnavailableError("invalid helpdesk response")
        return remote_id


@lru_cache
def get_remote_services() -> RemoteServices:
    s = get_settings()
    http = httpx.Client(
        base_url=s.remote_base_url, timeout=httpx.Timeout(s.remote_timeout_seconds, connect=1.0)
    )
    return RemoteServices(http, ConnectivityMonitor(http, ttl_seconds=s.connectivity_ttl_seconds))
