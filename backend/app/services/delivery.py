"""Deterministic interpretation of order status for customers (mirrors shipping_and_delivery.md).

"live" is reported only when the caller fetched the status from the carrier during this request
(`live=True`). Anything read from our database, even a value that originally came from the carrier,
is a stored record and is labelled "local_record" with the time it was saved.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.models import Order
from app.models.types import OrderStatus

DISPATCH_BUSINESS_DAYS = (1, 2)  # processing time
DELIVERY_BUSINESS_DAYS = (3, 8)  # 3-5 metro, 5-8 elsewhere: we do not store city tiers, so 3-8
DELAY_GRACE_BUSINESS_DAYS = 3  # "contact support 3 business days after the latest estimate"

_LABELS = {
    OrderStatus.PENDING: (
        "Pending",
        "Your order has been placed and is waiting for payment confirmation.",
    ),
    OrderStatus.PROCESSING: ("Processing", "Payment is confirmed and your order is being packed."),
    OrderStatus.SHIPPED: ("Shipped", "Your parcel is with the carrier."),
    OrderStatus.OUT_FOR_DELIVERY: (
        "Out for delivery",
        "The carrier expects to deliver your parcel today.",
    ),
    OrderStatus.DELIVERED: ("Delivered", "The carrier has marked your parcel as delivered."),
    OrderStatus.CANCELLED: ("Cancelled", "This order was cancelled before it shipped."),
    OrderStatus.RETURNED: ("Returned", "This order has been returned."),
}


@dataclass(frozen=True)
class DeliveryInfo:
    status: OrderStatus
    label: str
    explanation: str
    estimated_delivery_from: datetime | None
    estimated_delivery_to: datetime | None
    is_delayed: bool
    next_step: str | None
    data_source: str  # "live" (fetched from the carrier just now) or "local_record" (stored)
    as_of: datetime | None


def add_business_days(start: datetime, days: int) -> datetime:
    current = start
    added = 0
    while added < days:
        current += timedelta(days=1)
        if current.weekday() < 5:  # Monday-Friday
            added += 1
    return current


def describe_status(order: Order, now: datetime, *, live: bool = False) -> DeliveryInfo:
    label, explanation = _LABELS[order.status]
    est_from = est_to = None
    delayed = False
    next_step = None

    if order.status in (OrderStatus.PENDING, OrderStatus.PROCESSING):
        dispatch_from = add_business_days(order.placed_at, DISPATCH_BUSINESS_DAYS[0])
        dispatch_to = add_business_days(order.placed_at, DISPATCH_BUSINESS_DAYS[1])
        est_from = add_business_days(dispatch_from, DELIVERY_BUSINESS_DAYS[0])
        est_to = add_business_days(dispatch_to, DELIVERY_BUSINESS_DAYS[1])
        next_step = "You can still cancel this order or change the delivery address."
    elif order.status is OrderStatus.SHIPPED and order.shipped_at is not None:
        est_from = add_business_days(order.shipped_at, DELIVERY_BUSINESS_DAYS[0])
        est_to = add_business_days(order.shipped_at, DELIVERY_BUSINESS_DAYS[1])
        if now > add_business_days(est_to, DELAY_GRACE_BUSINESS_DAYS):
            delayed = True
            next_step = (
                "Your parcel is later than expected. We can open a support ticket to trace it."
            )
    elif order.status is OrderStatus.DELIVERED and order.delivered_at is not None:
        explanation += f" Delivered on {order.delivered_at:%d %b %Y}."
        next_step = (
            "If something is wrong with the order, you can check whether it can be returned."
        )

    if order.tracking_number and order.carrier:
        explanation += f" Carrier: {order.carrier}, tracking number {order.tracking_number}."

    # Never infer "live" from the stored status_source: a saved carrier value is still stored.
    source = "live" if live else "local_record"
    return DeliveryInfo(
        order.status,
        label,
        explanation,
        est_from,
        est_to,
        delayed,
        next_step,
        source,
        now if live else order.status_synced_at,
    )
