"""Pure rule tests: in-memory objects, no database."""

from datetime import UTC, datetime, timedelta

import pytest

from app.models import Order, OrderItem, Product
from app.models.types import DataSource, OrderStatus
from app.services.delivery import add_business_days, describe_status
from app.services.eligibility import (
    RETURN_SHIPPING_FEE_CENTS,
    Code,
    RefundReason,
    assess_refund,
    assess_return,
)

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)  # a Monday


def product(sku="P-1", price=599900, *, final_sale=False, warranty=12) -> Product:
    return Product(
        sku=sku,
        name=sku,
        category="electronics",
        price_cents=price,
        is_final_sale=final_sale,
        warranty_months=warranty,
    )


def order(status=OrderStatus.DELIVERED, *, delivered_days_ago=5, products=None, qty=1) -> Order:
    products = products or [product()]
    items = [OrderItem(product=p, quantity=qty, unit_price_cents=p.price_cents) for p in products]
    return Order(
        order_number="ORD-10001",
        status=status,
        placed_at=NOW - timedelta(days=40),
        shipped_at=NOW - timedelta(days=38),
        delivered_at=None
        if delivered_days_ago is None
        else NOW - timedelta(days=delivered_days_ago),
        total_cents=sum(i.unit_price_cents * i.quantity for i in items),
        items=items,
        status_source=DataSource.LOCAL,
    )


# ---------- returns ----------


def test_delivered_within_window_is_returnable():
    r = assess_return(order(delivered_days_ago=7), NOW)
    assert r.eligible and r.code is Code.ELIGIBLE
    assert r.days_remaining == 23
    assert r.conditions


def test_last_day_of_window_is_still_returnable():
    assert assess_return(order(delivered_days_ago=30), NOW).eligible


def test_window_expired_without_warranty():
    r = assess_return(order(delivered_days_ago=31, products=[product(warranty=0)]), NOW)
    assert not r.eligible and r.code is Code.WINDOW_EXPIRED


def test_window_expired_with_active_warranty_points_to_claim():
    r = assess_return(order(delivered_days_ago=45, products=[product(warranty=24)]), NOW)
    assert not r.eligible and r.code is Code.WARRANTY_CLAIM_POSSIBLE


def test_final_sale_only_order_is_not_returnable():
    r = assess_return(order(products=[product("HOODIE", final_sale=True, warranty=0)]), NOW)
    assert not r.eligible and r.code is Code.NO_ELIGIBLE_ITEMS
    assert r.items[0].reason is Code.FINAL_SALE


def test_mixed_order_flags_final_sale_item():
    r = assess_return(order(products=[product("A"), product("GIFT", final_sale=True)]), NOW)
    assert r.eligible
    assert [i.returnable for i in r.items] == [True, False]


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (OrderStatus.PENDING, Code.NOT_DELIVERED_CAN_CANCEL),
        (OrderStatus.PROCESSING, Code.NOT_DELIVERED_CAN_CANCEL),
        (OrderStatus.SHIPPED, Code.NOT_DELIVERED_YET),
        (OrderStatus.OUT_FOR_DELIVERY, Code.NOT_DELIVERED_YET),
        (OrderStatus.CANCELLED, Code.ORDER_CANCELLED),
        (OrderStatus.RETURNED, Code.ALREADY_RETURNED),
    ],
)
def test_non_delivered_statuses_are_not_returnable(status, code):
    r = assess_return(order(status, delivered_days_ago=None), NOW)
    assert not r.eligible and r.code is code


def test_delivered_without_date_needs_a_human():
    r = assess_return(order(delivered_days_ago=None), NOW)
    assert not r.eligible and r.code is Code.MISSING_DELIVERY_DATE


# ---------- refunds ----------


def test_refund_change_of_mind_deducts_shipping_fee():
    r = assess_refund(order(products=[product(price=599900)]), NOW, RefundReason.CHANGED_MIND)
    assert r.eligible and r.route == "return_then_refund"
    assert r.deductions_cents == RETURN_SHIPPING_FEE_CENTS
    assert r.estimated_refund_cents == 599900 - RETURN_SHIPPING_FEE_CENTS
    assert r.requires_human_approval


@pytest.mark.parametrize(
    "reason", [RefundReason.DEFECTIVE, RefundReason.DAMAGED_IN_TRANSIT, RefundReason.WRONG_ITEM]
)
def test_refund_our_fault_has_no_fee(reason):
    r = assess_refund(order(), NOW, reason)
    assert r.deductions_cents == 0 and r.estimated_refund_cents == 599900


def test_refund_excludes_final_sale_items():
    o = order(
        products=[product("A", price=249900), product("HOODIE", price=149900, final_sale=True)]
    )
    r = assess_refund(o, NOW, RefundReason.CHANGED_MIND)
    assert r.items_total_cents == 249900
    assert "HOODIE" in r.explanation


def test_refund_before_shipping_goes_through_cancellation():
    r = assess_refund(
        order(OrderStatus.PROCESSING, delivered_days_ago=None), NOW, RefundReason.CHANGED_MIND
    )
    assert r.eligible and r.route == "cancel_order"
    assert r.estimated_refund_cents == r.items_total_cents
    assert r.requires_human_approval


def test_refund_after_window_defect_routes_to_warranty():
    o = order(delivered_days_ago=45, products=[product(warranty=24)])
    r = assess_refund(o, NOW, RefundReason.DEFECTIVE)
    assert not r.eligible and r.route == "warranty_claim"
    assert r.estimated_refund_cents == 0


def test_refund_after_window_change_of_mind_is_refused():
    o = order(delivered_days_ago=45, products=[product(warranty=24)])
    r = assess_refund(o, NOW, RefundReason.CHANGED_MIND)
    assert not r.eligible and r.route == "none"


def test_refund_cheaper_than_fee_is_not_positive():
    r = assess_refund(order(products=[product(price=10000)]), NOW, RefundReason.CHANGED_MIND)
    assert not r.eligible and r.code is Code.AMOUNT_NOT_POSITIVE


def test_refund_shipped_order_not_eligible():
    r = assess_refund(
        order(OrderStatus.SHIPPED, delivered_days_ago=None), NOW, RefundReason.DEFECTIVE
    )
    assert not r.eligible and r.code is Code.NOT_DELIVERED_YET


# ---------- delivery ----------


def test_business_days_skip_weekends():
    friday = datetime(2026, 6, 12, tzinfo=UTC)
    assert add_business_days(friday, 1).weekday() == 0  # Monday


def test_shipped_on_time_is_not_delayed():
    o = order(OrderStatus.SHIPPED, delivered_days_ago=None)
    o.shipped_at = NOW - timedelta(days=2)
    info = describe_status(o, NOW)
    assert not info.is_delayed and info.estimated_delivery_to > NOW
    assert info.data_source == "local_record"


def test_shipped_long_ago_is_delayed():
    o = order(OrderStatus.SHIPPED, delivered_days_ago=None)
    o.shipped_at = NOW - timedelta(days=30)
    assert describe_status(o, NOW).is_delayed
