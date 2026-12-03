"""Live carrier refresh for one order (Phase 8).

`refresh_status` asks the carrier for the current status. Only when that call succeeds *now*
is the result live; every other outcome (offline, timeout, unknown shipment, odd data) leaves
the stored record untouched and reports why, so callers label the answer as stored.

Updates are forward-only (shipped -> out_for_delivery -> delivered -> returned): a carrier
answer that is behind our record never moves an order backwards.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.integrations.remote import RemoteError, RemoteServices
from app.models import Order
from app.models.types import DataSource, OrderStatus

_RANK = {
    OrderStatus.SHIPPED: 0,
    OrderStatus.OUT_FOR_DELIVERY: 1,
    OrderStatus.DELIVERED: 2,
    OrderStatus.RETURNED: 3,
}


@dataclass(frozen=True)
class TrackingResult:
    live: bool
    reason: str | None = None  # why it is not live
    changed: bool = False  # the stored record was updated from the carrier


def refresh_status(
    db: Session, order: Order, remote: RemoteServices | None, now: datetime
) -> TrackingResult:
    if order.status not in _RANK:
        return TrackingResult(False, "not_with_carrier")  # pending, processing, cancelled
    if remote is None:
        return TrackingResult(False, "tracking_disabled")
    if not remote.monitor.is_online():
        return TrackingResult(False, "offline")  # no network I/O while offline
    try:
        tracking = remote.track(order.order_number)
    except RemoteError:
        return TrackingResult(False, "unavailable")
    if tracking is None:
        return TrackingResult(False, "carrier_unknown")
    if _RANK[tracking.status] < _RANK[order.status]:
        return TrackingResult(False, "carrier_behind_record")

    changed = tracking.status is not order.status
    order.status = tracking.status
    if tracking.carrier:
        order.carrier = tracking.carrier
    if tracking.shipped_at and order.shipped_at is None:
        order.shipped_at = tracking.shipped_at
    if tracking.delivered_at and order.delivered_at is None:
        order.delivered_at = tracking.delivered_at
    order.status_source = DataSource.REMOTE
    order.status_synced_at = now
    db.commit()
    return TrackingResult(True, None, changed)
