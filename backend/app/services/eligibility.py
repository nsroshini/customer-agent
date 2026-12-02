"""Deterministic return and refund eligibility rules. No LLM involvement.

Every constant mirrors data/sample_documents/returns_and_refunds.md and warranty.md. If the
policy documents change, these values must be updated too (they are deliberately not parsed
from the documents: business rules must not depend on text that could be edited or injected).

These functions only *assess* eligibility. They never issue a refund; every refund needs a
human support agent's approval.
"""

import enum
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.models import Order, OrderItem
from app.models.types import OrderStatus

RETURN_WINDOW_DAYS = 30  # returns_and_refunds.md > Return window
RETURN_SHIPPING_FEE_CENTS = 150_00  # returns_and_refunds.md > Return shipping costs (150 INR)
REFUND_PROCESSING = "5 to 7 business days after the returned item is received and inspected"
CANCELLATION_REFUND_PROCESSING = "3 to 5 business days after cancellation"  # payments doc


class RefundReason(enum.StrEnum):
    CHANGED_MIND = "changed_mind"
    WRONG_SIZE = "wrong_size"
    DEFECTIVE = "defective"
    DAMAGED_IN_TRANSIT = "damaged_in_transit"
    WRONG_ITEM = "wrong_item"


# Our-fault reasons: return shipping is free (returns_and_refunds.md > Return shipping costs).
FREE_RETURN_REASONS = {
    RefundReason.DEFECTIVE,
    RefundReason.DAMAGED_IN_TRANSIT,
    RefundReason.WRONG_ITEM,
}


class Code(enum.StrEnum):
    ELIGIBLE = "eligible"
    NOT_DELIVERED_CAN_CANCEL = "not_delivered_can_cancel"
    NOT_DELIVERED_YET = "not_delivered_yet"
    ORDER_CANCELLED = "order_cancelled"
    ALREADY_RETURNED = "already_returned"
    MISSING_DELIVERY_DATE = "missing_delivery_date"
    WINDOW_EXPIRED = "return_window_expired"
    FINAL_SALE = "final_sale"
    NO_ELIGIBLE_ITEMS = "no_eligible_items"
    WARRANTY_CLAIM_POSSIBLE = "warranty_claim_possible"
    AMOUNT_NOT_POSITIVE = "refund_amount_not_positive"


@dataclass(frozen=True)
class ItemAssessment:
    sku: str
    name: str
    quantity: int
    line_total_cents: int
    returnable: bool
    reason: Code
    warranty_active: bool


@dataclass
class ReturnAssessment:
    order_number: str
    eligible: bool
    code: Code
    explanation: str
    window_ends_at: datetime | None = None
    days_remaining: int | None = None
    items: list[ItemAssessment] = field(default_factory=list)
    conditions: list[str] = field(default_factory=list)


@dataclass
class RefundAssessment:
    order_number: str
    eligible: bool
    code: Code
    explanation: str
    route: str  # "return_then_refund" | "cancel_order" | "warranty_claim" | "none"
    reason: RefundReason
    items_total_cents: int = 0
    deductions_cents: int = 0
    estimated_refund_cents: int = 0
    processing_time: str | None = None
    requires_human_approval: bool = True  # always: the system never approves refunds itself
    items: list[ItemAssessment] = field(default_factory=list)


RETURN_CONDITIONS = [
    "Item is unused and in its original packaging",
    "All accessories, manuals and free gifts are included",
    "Apparel has its original tags attached",
]


def _add_months(moment: datetime, months: int) -> datetime:
    month_index = moment.month - 1 + months
    year, month = moment.year + month_index // 12, month_index % 12 + 1
    # Clamp the day for shorter months (e.g. 31 Jan + 1 month -> 28/29 Feb).
    for day in (moment.day, 30, 29, 28):
        try:
            return moment.replace(year=year, month=month, day=day)
        except ValueError:
            continue
    raise ValueError("unreachable")


def _assess_items(order: Order, now: datetime, within_window: bool) -> list[ItemAssessment]:
    assessed = []
    for item in order.items:
        product = item.product
        warranty_active = bool(
            order.delivered_at
            and product.warranty_months > 0
            and now <= _add_months(order.delivered_at, product.warranty_months)
        )
        if product.is_final_sale:
            returnable, reason = False, Code.FINAL_SALE
        elif not within_window:
            returnable, reason = False, Code.WINDOW_EXPIRED
        else:
            returnable, reason = True, Code.ELIGIBLE
        assessed.append(
            ItemAssessment(
                sku=product.sku,
                name=product.name,
                quantity=item.quantity,
                line_total_cents=_line_total(item),
                returnable=returnable,
                reason=reason,
                warranty_active=warranty_active,
            )
        )
    return assessed


def _line_total(item: OrderItem) -> int:
    return item.quantity * item.unit_price_cents


_STATUS_BLOCKS: dict[OrderStatus, tuple[Code, str]] = {
    OrderStatus.PENDING: (
        Code.NOT_DELIVERED_CAN_CANCEL,
        "The order has not shipped yet, so it cannot be returned, but it can still be cancelled.",
    ),
    OrderStatus.PROCESSING: (
        Code.NOT_DELIVERED_CAN_CANCEL,
        "The order has not shipped yet, so it cannot be returned, but it can still be cancelled.",
    ),
    OrderStatus.SHIPPED: (
        Code.NOT_DELIVERED_YET,
        "The order is on its way. Returns are possible after delivery.",
    ),
    OrderStatus.OUT_FOR_DELIVERY: (
        Code.NOT_DELIVERED_YET,
        "The order is out for delivery. Returns are possible after delivery.",
    ),
    OrderStatus.CANCELLED: (
        Code.ORDER_CANCELLED,
        "The order was cancelled, so there is nothing to return.",
    ),
    OrderStatus.RETURNED: (Code.ALREADY_RETURNED, "This order has already been returned."),
}


def assess_return(order: Order, now: datetime) -> ReturnAssessment:
    if order.status in _STATUS_BLOCKS:
        code, text = _STATUS_BLOCKS[order.status]
        return ReturnAssessment(order.order_number, False, code, text)

    if order.delivered_at is None:  # delivered but no date: data problem -> a human decides
        return ReturnAssessment(
            order.order_number,
            False,
            Code.MISSING_DELIVERY_DATE,
            "The delivery date is missing from our records, "
            "so a support agent needs to check this order.",
        )

    window_ends = order.delivered_at + timedelta(days=RETURN_WINDOW_DAYS)
    within = now <= window_ends
    items = _assess_items(order, now, within)
    days_remaining = max(0, (window_ends - now).days) if within else 0

    if any(i.returnable for i in items):
        return ReturnAssessment(
            order.order_number,
            True,
            Code.ELIGIBLE,
            f"Eligible items can be returned until {window_ends:%d %b %Y} "
            f"({days_remaining} days left).",
            window_ends,
            days_remaining,
            items,
            RETURN_CONDITIONS,
        )
    if not within:
        code = (
            Code.WARRANTY_CLAIM_POSSIBLE
            if any(i.warranty_active for i in items)
            else Code.WINDOW_EXPIRED
        )
        text = f"The {RETURN_WINDOW_DAYS}-day return window ended on {window_ends:%d %b %Y}."
        if code is Code.WARRANTY_CLAIM_POSSIBLE:
            text += (
                " Some items are still under warranty, so a warranty claim is possible"
                " for a manufacturing defect."
            )
        return ReturnAssessment(order.order_number, False, code, text, window_ends, 0, items)
    return ReturnAssessment(
        order.order_number,
        False,
        Code.NO_ELIGIBLE_ITEMS,
        "None of the items in this order can be returned "
        "(final-sale items and gift cards are not returnable).",
        window_ends,
        days_remaining,
        items,
    )


def assess_refund(order: Order, now: datetime, reason: RefundReason) -> RefundAssessment:
    base = {"order_number": order.order_number, "reason": reason}

    if order.status in (OrderStatus.PENDING, OrderStatus.PROCESSING):
        return RefundAssessment(
            **base,
            eligible=True,
            code=Code.NOT_DELIVERED_CAN_CANCEL,
            route="cancel_order",
            explanation="The order has not shipped yet. "
            "If it is cancelled, the full amount is refunded.",
            items_total_cents=order.total_cents,
            estimated_refund_cents=order.total_cents,
            processing_time=CANCELLATION_REFUND_PROCESSING,
        )

    ret = assess_return(order, now)
    if ret.code is Code.WARRANTY_CLAIM_POSSIBLE and reason in FREE_RETURN_REASONS:
        return RefundAssessment(
            **base,
            eligible=False,
            code=ret.code,
            route="warranty_claim",
            items=ret.items,
            explanation=ret.explanation + " Under warranty the item is repaired or replaced, "
            "and refunded only if neither is possible.",
        )
    if not ret.eligible:
        return RefundAssessment(
            **base,
            eligible=False,
            code=ret.code,
            route="none",
            explanation=ret.explanation,
            items=ret.items,
        )

    items_total = sum(i.line_total_cents for i in ret.items if i.returnable)
    fee = 0 if reason in FREE_RETURN_REASONS else RETURN_SHIPPING_FEE_CENTS
    refund = items_total - fee
    if refund <= 0:
        return RefundAssessment(
            **base,
            eligible=False,
            code=Code.AMOUNT_NOT_POSITIVE,
            route="none",
            items=ret.items,
            items_total_cents=items_total,
            deductions_cents=fee,
            explanation="The return shipping fee would be equal to or larger than the refund.",
        )
    excluded = [i.name for i in ret.items if not i.returnable]
    text = "The returnable items can be refunded after they are returned and inspected."
    if fee:
        text += f" A return shipping fee of INR {fee / 100:,.0f} is deducted."
    if excluded:
        text += f" Not refundable: {', '.join(excluded)}."
    return RefundAssessment(
        **base,
        eligible=True,
        code=Code.ELIGIBLE,
        route="return_then_refund",
        explanation=text,
        items_total_cents=items_total,
        deductions_cents=fee,
        estimated_refund_cents=refund,
        processing_time=REFUND_PROCESSING,
        items=ret.items,
    )
