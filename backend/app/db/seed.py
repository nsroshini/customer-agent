"""Load synthetic demo data (users, products, orders).

Usage (from backend/, after `alembic upgrade head`):
    .venv\\Scripts\\python -m app.db.seed           # refuses if data already exists
    .venv\\Scripts\\python -m app.db.seed --reset   # wipes demo tables first

All demo accounts get the password from SEED_DEMO_PASSWORD in .env.
"""

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import REPO_ROOT, get_settings
from app.db.session import SessionLocal
from app.models import (
    AuditLog,
    Conversation,
    Message,
    Order,
    OrderItem,
    Product,
    RevokedToken,
    SupportTicket,
    SyncOutbox,
    User,
)
from app.models.types import OrderStatus, RoleName
from app.security.passwords import hash_password
from app.services.auth_service import get_role

DATA_DIR = REPO_ROOT / "data"


def _load_json(path: Path) -> dict | list:
    return json.loads(path.read_text(encoding="utf-8"))


def _days_ago(now: datetime, days: int | None) -> datetime | None:
    return None if days is None else now - timedelta(days=days)


def reset(db: Session) -> None:
    # Children first (foreign keys). Chat data and tickets reference users and orders.
    for model in (
        Message,
        SupportTicket,
        Conversation,
        SyncOutbox,
        OrderItem,
        Order,
        Product,
        AuditLog,
        RevokedToken,
        User,
    ):
        db.execute(delete(model))
    db.commit()


def seed(db: Session, demo_password: str) -> dict[str, int]:
    now = datetime.now(UTC)
    products_data = _load_json(DATA_DIR / "sample_products" / "products.json")
    orders_data = _load_json(DATA_DIR / "sample_orders" / "orders.json")

    products = {p["sku"]: Product(**p) for p in products_data}
    db.add_all(products.values())

    password_hash = hash_password(demo_password)  # hash once; identical for all demo users
    users: dict[str, User] = {}
    for u in orders_data["users"]:
        users[u["email"]] = User(
            email=u["email"],
            full_name=u["full_name"],
            password_hash=password_hash,
            role=get_role(db, RoleName(u["role"])),
        )
    db.add_all(users.values())
    db.flush()  # assigns user ids

    for o in orders_data["orders"]:
        items = [
            OrderItem(
                product=products[i["sku"]],
                quantity=i["quantity"],
                unit_price_cents=products[i["sku"]].price_cents,
            )
            for i in o["items"]
        ]
        db.add(
            Order(
                order_number=o["order_number"],
                user_id=users[o["customer"]].id,
                status=OrderStatus(o["status"]),
                placed_at=_days_ago(now, o["placed_days_ago"]),
                shipped_at=_days_ago(now, o.get("shipped_days_ago")),
                delivered_at=_days_ago(now, o.get("delivered_days_ago")),
                carrier=o.get("carrier"),
                tracking_number=o.get("tracking_number"),
                total_cents=sum(i.quantity * i.unit_price_cents for i in items),
                ship_city=o["ship_city"],
                ship_country=o["ship_country"],
                items=items,
            )
        )
    db.commit()
    return {"products": len(products), "users": len(users), "orders": len(orders_data["orders"])}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed synthetic demo data.")
    parser.add_argument("--reset", action="store_true", help="delete existing demo data first")
    args = parser.parse_args(argv)

    settings = get_settings()
    if settings.environment == "production":
        # --reset deletes every user, order, ticket and audit record, and the demo accounts
        # share one known password: neither may ever touch a production database (Phase 9).
        print("Refusing to seed: ENVIRONMENT=production. Demo data is for development only.")
        return 2
    secret = settings.seed_demo_password
    if secret is None or len(secret.get_secret_value()) < 12:
        print("SEED_DEMO_PASSWORD must be set in .env (at least 12 characters).")
        return 1

    with SessionLocal() as db:
        if args.reset:
            reset(db)
        elif db.scalar(select(Product.id).limit(1)) is not None:
            print("Data already present. Use --reset to wipe and reseed.")
            return 1
        counts = seed(db, secret.get_secret_value())
    print(f"Seeded: {counts}. Demo logins use SEED_DEMO_PASSWORD from .env.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
