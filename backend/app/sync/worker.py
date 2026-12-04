"""Background sync worker: one daemon thread that drains the outbox every few seconds.

Cheap by design: it sleeps on an Event (no busy loop), opens a DB session only per run, and
`run_once` returns without network I/O while the connectivity monitor says we are offline.
"""

import logging
import threading

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.integrations.remote import RemoteServices
from app.security import audit_chain
from app.sync import outbox

logger = logging.getLogger(__name__)


class SyncWorker:
    def __init__(self, remote: RemoteServices, interval_seconds: float) -> None:
        self._remote = remote
        self._interval = interval_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="sync-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _loop(self) -> None:
        logger.info("sync worker started (every %.0fs)", self._interval)
        while not self._stop.is_set():
            try:
                with SessionLocal() as db:
                    report = outbox.run_once(db, self._remote, settings=get_settings())
                    audit_chain.seal(db)  # picks up rows written with commit=False
                if report.sent or report.failed or report.conflicts:
                    logger.info("sync: %s", report)
            except Exception:  # keep the thread alive; the queue is durable
                logger.exception("sync worker run failed")
            self._stop.wait(self._interval)
        logger.info("sync worker stopped")
