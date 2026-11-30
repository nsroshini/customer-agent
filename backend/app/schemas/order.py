from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.types import DataSource, OrderStatus


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sku: str
    product_name: str
    quantity: int
    unit_price_cents: int


class OrderOut(BaseModel):
    """Customer-facing order view. Internal ids (user_id, row ids) are deliberately excluded."""

    model_config = ConfigDict(from_attributes=True)

    order_number: str
    status: OrderStatus
    placed_at: datetime
    shipped_at: datetime | None
    delivered_at: datetime | None
    carrier: str | None
    tracking_number: str | None
    total_cents: int
    ship_city: str
    ship_country: str
    status_source: DataSource
    status_synced_at: datetime | None
    items: list[OrderItemOut]
