"""The six allowlisted support tools. Thin wrappers over deterministic services.

The LLM may only choose a tool and fill in its arguments. It never writes SQL, never sees
another customer's data and never decides an outcome: eligibility comes from
services.eligibility, priority from services.tickets.
"""

import dataclasses
import enum
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
)
from sqlalchemy import or_, select

from app.models import Order, Product
from app.models.types import RoleName
from app.rag.safety import clean_text
from app.services import eligibility, order_access, tickets, tracking
from app.services.delivery import describe_status
from app.tools.registry import Tool, ToolContext, ToolError

ALL_ROLES = frozenset(RoleName)
CUSTOMER_ONLY = frozenset({RoleName.CUSTOMER})


def _order_not_found() -> ToolError:
    return ToolError("order_not_found", "I could not find that order on your account.")


OrderNumber = Annotated[
    str,
    # Normalise first: StringConstraints checks the pattern before its own transforms.
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(max_length=20, pattern=r"^ORD-\d{5,10}$"),
]


def _cleaned(min_len: int) -> AfterValidator:
    def check(value: str) -> str:
        value = clean_text(value).strip()
        if len(value) < min_len:
            raise ValueError(f"must contain at least {min_len} visible characters")
        return value

    return AfterValidator(check)


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------- serialisation ----------


def _inr(cents: int) -> str:
    return f"INR {cents / 100:,.2f}"


def _jsonable(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {k: _jsonable(v) for k, v in dataclasses.asdict(value).items()}
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _order_summary(order: Order) -> dict[str, Any]:
    return {
        "order_number": order.order_number,
        "status": order.status.value,
        "placed_at": order.placed_at.isoformat(),
        "total": _inr(order.total_cents),
        "item_count": sum(i.quantity for i in order.items),
    }


def _authorised_order(ctx: ToolContext, order_number: str) -> Order:
    order = order_access.get_order(ctx.db, ctx.user, order_number)
    if order is None:  # missing and not-yours look identical
        raise _order_not_found()
    return order


# ---------- 1. product lookup ----------


class ProductLookupArgs(_Args):
    query: Annotated[str, Field(max_length=80), _cleaned(2)]
    category: Literal["electronics", "home", "apparel", "accessories"] | None = None


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def product_lookup(ctx: ToolContext, args: ProductLookupArgs) -> dict[str, Any]:
    pattern = f"%{_escape_like(args.query)}%"
    match = Product.name.ilike(pattern, escape="\\")
    if any(ch.isdigit() for ch in args.query):
        # SKUs only for code-like queries ("ELEC-1001", "3003"); a plain word such as "app"
        # must not match the SKU prefix "APP-" (Phase 10 remediation follow-up).
        match = or_(match, Product.sku.ilike(pattern, escape="\\"))
    stmt = select(Product).where(Product.is_active.is_(True), match)
    if args.category:
        stmt = stmt.where(Product.category == args.category)
    products = ctx.db.scalars(stmt.order_by(Product.name).limit(5)).all()
    return {
        "products": [
            {
                "sku": p.sku,
                "name": p.name,
                "category": p.category,
                "price": _inr(p.price_cents),
                "in_stock": p.stock_qty > 0,
                "warranty_months": p.warranty_months,
                "final_sale": p.is_final_sale,
                "description": p.description,
            }
            for p in products
        ]
    }


# ---------- 2. orders (own orders only) ----------


class NoArgs(_Args):
    pass


def list_my_orders(ctx: ToolContext, _args: NoArgs) -> dict[str, Any]:
    return {"orders": [_order_summary(o) for o in order_access.list_orders(ctx.db, ctx.user)[:20]]}


class OrderArgs(_Args):
    order_number: OrderNumber


def order_status(ctx: ToolContext, args: OrderArgs) -> dict[str, Any]:
    order = _authorised_order(ctx, args.order_number)
    # Try the carrier first; on any failure the stored record is used and labelled as such.
    live = tracking.refresh_status(ctx.db, order, ctx.remote, ctx.now)
    info = describe_status(order, ctx.now, live=live.live)
    return {
        **_order_summary(order),
        "items": [
            {"name": i.product.name, "quantity": i.quantity, "unit_price": _inr(i.unit_price_cents)}
            for i in order.items
        ],
        "delivery": _jsonable(info),
        "tracking": {"live": live.live, "reason": live.reason},
    }


# ---------- 3./4. eligibility ----------


def check_return_eligibility(ctx: ToolContext, args: OrderArgs) -> dict[str, Any]:
    order = _authorised_order(ctx, args.order_number)
    return _jsonable(eligibility.assess_return(order, ctx.now))


class RefundArgs(OrderArgs):
    reason: eligibility.RefundReason


def check_refund_eligibility(ctx: ToolContext, args: RefundArgs) -> dict[str, Any]:
    order = _authorised_order(ctx, args.order_number)
    result = _jsonable(eligibility.assess_refund(order, ctx.now, args.reason))
    result["estimated_refund"] = _inr(result["estimated_refund_cents"])
    result["note"] = "This is an eligibility check only. A support agent approves every refund."
    return result


# ---------- 5. support ticket ----------


class TicketArgs(_Args):
    category: tickets.TicketCategory
    summary: Annotated[str, Field(max_length=2000), _cleaned(10)]
    order_number: OrderNumber | None = None
    idempotency_key: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{8,64}$")] | None = (
        None
    )


def create_support_ticket(ctx: ToolContext, args: TicketArgs) -> dict[str, Any]:
    order = _authorised_order(ctx, args.order_number) if args.order_number else None
    try:
        ticket, created = tickets.create_ticket(
            ctx.db,
            ctx.user,
            category=args.category,
            summary=args.summary,
            order=order,
            conversation_id=ctx.conversation_id,
            idempotency_key=args.idempotency_key,
        )
    except tickets.TicketConflictError:
        raise ToolError(
            "idempotency_conflict", "This request could not be processed. Please try again."
        ) from None
    return {
        "ticket_number": ticket.ticket_number,
        "category": ticket.category,
        "priority": ticket.priority.value,
        "status": ticket.status.value,
        "created": created,
        "order_number": order.order_number if order else None,
    }


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in (
        Tool(
            "product_lookup",
            "Search active products by name or SKU.",
            ProductLookupArgs,
            product_lookup,
            ALL_ROLES,
        ),
        Tool(
            "list_my_orders",
            "List the signed-in customer's own orders.",
            NoArgs,
            list_my_orders,
            ALL_ROLES,
        ),
        Tool(
            "order_status",
            "Status and delivery estimate for one of the customer's orders.",
            OrderArgs,
            order_status,
            ALL_ROLES,
        ),
        Tool(
            "check_return_eligibility",
            "Check whether an order can be returned (rules-based).",
            OrderArgs,
            check_return_eligibility,
            ALL_ROLES,
        ),
        Tool(
            "check_refund_eligibility",
            "Estimate refund eligibility (rules-based, needs human approval).",
            RefundArgs,
            check_refund_eligibility,
            ALL_ROLES,
        ),
        Tool(
            "create_support_ticket",
            "Open a support ticket for the signed-in customer.",
            TicketArgs,
            create_support_ticket,
            CUSTOMER_ONLY,
        ),
    )
}
