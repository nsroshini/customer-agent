"""Authorised order access. Every order read in the app (API now, agent tools later) goes here.

Rule: customers see only their own orders; support agents and admins may see any order.
A customer asking for someone else's order gets the same result as a non-existent order,
so order numbers cannot be probed.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Order, User
from app.models.types import RoleName
from app.security import audit


def list_orders(db: Session, user: User) -> list[Order]:
    stmt = select(Order).where(Order.user_id == user.id).order_by(Order.placed_at.desc())
    return list(db.scalars(stmt))


def get_order(db: Session, user: User, order_number: str) -> Order | None:
    order = db.scalar(select(Order).where(Order.order_number == order_number))
    is_staff = user.role_name in (RoleName.SUPPORT_AGENT, RoleName.ADMIN)

    if order is None:
        audit.record(
            db,
            "order.read",
            "failure",
            actor_user_id=user.id,
            resource_type="order",
            resource_id=order_number,
            details={"reason": "not_found"},
        )
        return None
    if not is_staff and order.user_id != user.id:
        audit.record(
            db,
            "order.read",
            "denied",
            actor_user_id=user.id,
            resource_type="order",
            resource_id=order_number,
            details={"reason": "not_owner"},
        )
        return None

    audit.record(
        db,
        "order.read",
        "success",
        actor_user_id=user.id,
        resource_type="order",
        resource_id=order_number,
    )
    return order
