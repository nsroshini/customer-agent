import dataclasses
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, status

from app.integrations.remote import RemoteServices, get_remote_services
from app.models import Order
from app.models.types import utcnow
from app.schemas.order import OrderItemOut, OrderOut
from app.security.deps import CurrentUser, DbSession
from app.security.ratelimit import per_user
from app.services import order_access, tracking
from app.services.delivery import describe_status

router = APIRouter(prefix="/api/orders", tags=["orders"])

ORDER_NUMBER_PATTERN = r"^ORD-\d{5,10}$"


def to_order_out(order: Order) -> OrderOut:
    items = [
        OrderItemOut(
            sku=item.product.sku,
            product_name=item.product.name,
            quantity=item.quantity,
            unit_price_cents=item.unit_price_cents,
        )
        for item in order.items
    ]
    fields = {name: getattr(order, name) for name in OrderOut.model_fields if name != "items"}
    return OrderOut(**fields, items=items)


@router.get("", response_model=list[OrderOut])
def list_my_orders(user: CurrentUser, db: DbSession) -> list[OrderOut]:
    """Always the caller's own orders, whatever their role."""
    return [to_order_out(o) for o in order_access.list_orders(db, user)]


@router.get("/{order_number}", response_model=OrderOut)
def get_order(
    order_number: Annotated[str, Path(pattern=ORDER_NUMBER_PATTERN)],
    user: CurrentUser,
    db: DbSession,
) -> OrderOut:
    order = order_access.get_order(db, user, order_number)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    return to_order_out(order)


@router.get("/{order_number}/tracking", dependencies=per_user("tracking"))
def check_tracking(
    order_number: Annotated[str, Path(pattern=ORDER_NUMBER_PATTERN)],
    user: CurrentUser,
    db: DbSession,
    remote: Annotated[RemoteServices | None, Depends(get_remote_services)],
) -> dict[str, Any]:
    """Ask the carrier now. `live` is true only if that call succeeded during this request;
    otherwise the stored record is returned with the reason and the time it was saved."""
    order = order_access.get_order(db, user, order_number)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    now = utcnow()
    result = tracking.refresh_status(db, order, remote, now)
    return {
        "live": result.live,
        "reason": result.reason,
        "changed": result.changed,
        "delivery": dataclasses.asdict(describe_status(order, now, live=result.live)),
        "order": to_order_out(order),
    }
