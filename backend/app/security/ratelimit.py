"""In-memory sliding-window rate limiting (single process, no extra dependency).

Phase 9 finding: nothing limited request rates. Login attempts across many accounts (password
spraying; each attempt costs an Argon2 hash), registrations, chat turns (LLM/GPU time) and
live carrier lookups could all be driven at any rate by one client.

Limits are per client IP for anonymous endpoints and per user for signed-in ones. Memory is
bounded: at most `MAX_KEYS` keys are tracked, each holding at most `limit` timestamps.
Limitation: behind a reverse proxy all clients share one IP; the proxy must then rate-limit
or forward a trusted client address (Phase 11 deployment note).
"""

import logging
import threading
import time
from collections import deque
from collections.abc import Callable

from fastapi import Depends, HTTPException, Request, status

from app.core.config import get_settings
from app.security.deps import CurrentUser

logger = logging.getLogger(__name__)

MAX_KEYS = 10_000


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_seconds: float) -> float | None:
        """Record one request. Returns None if allowed, else seconds until a retry may succeed."""
        now = self._clock()
        with self._lock:
            hits = self._hits.get(key)
            if hits is None:
                if len(self._hits) >= MAX_KEYS:
                    self._evict(now, window_seconds)
                hits = self._hits[key] = deque()
            while hits and now - hits[0] >= window_seconds:
                hits.popleft()
            if len(hits) >= limit:
                return max(window_seconds - (now - hits[0]), 0.0)
            hits.append(now)
            return None

    def _evict(self, now: float, window_seconds: float) -> None:
        stale = [k for k, h in self._hits.items() if not h or now - h[-1] >= window_seconds]
        for k in stale:
            del self._hits[k]
        if len(self._hits) >= MAX_KEYS:  # still full: drop the oldest half
            for k in sorted(self._hits, key=lambda k: self._hits[k][-1])[: MAX_KEYS // 2]:
                del self._hits[k]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()

# scope -> (requests, window seconds). Generous for people, tight for scripts.
LIMITS: dict[str, tuple[int, float]] = {
    "login": (10, 60),  # per IP; per-account lockout still applies on top
    "register": (5, 3600),  # per IP
    "chat": (20, 60),  # per user (each turn may use the LLM)
    "kb_ask": (20, 60),
    "tracking": (20, 60),  # per user (each call may contact the carrier)
    "kb_upload": (20, 60),
    "sync_run": (10, 60),
}


def _check(scope: str, who: str) -> None:
    if not get_settings().rate_limit_enabled:
        return
    limit, window = LIMITS[scope]
    retry_after = limiter.hit(f"{scope}:{who}", limit, window)
    if retry_after is not None:
        logger.warning("rate limit hit scope=%s", scope)  # no IP or user id: keeps logs PII-free
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many requests. Please wait and try again.",
            headers={"Retry-After": str(max(int(retry_after) + 1, 1))},
        )


def limit_by_ip(scope: str) -> Callable[[Request], None]:
    def dependency(request: Request) -> None:
        _check(scope, request.client.host if request.client else "unknown")

    return dependency


def limit_by_user(scope: str) -> Callable[..., None]:
    def dependency(user: CurrentUser) -> None:
        _check(scope, f"user-{user.id}")

    return dependency


def per_ip(scope: str) -> list:
    """Route decorator argument: `@router.post(..., dependencies=per_ip("login"))`."""
    return [Depends(limit_by_ip(scope))]


def per_user(scope: str) -> list:
    return [Depends(limit_by_user(scope))]
