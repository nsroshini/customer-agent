"""Import every model here so Base.metadata knows all tables (used by Alembic and tests)."""

from app.models.catalog import Product
from app.models.order import Order, OrderItem
from app.models.support import Conversation, Message, SupportTicket
from app.models.system import AuditLog, KBDocument, SyncOutbox
from app.models.user import LoginSource, RevokedToken, Role, User

__all__ = [
    "AuditLog",
    "Conversation",
    "KBDocument",
    "LoginSource",
    "Message",
    "Order",
    "OrderItem",
    "Product",
    "RevokedToken",
    "Role",
    "SupportTicket",
    "SyncOutbox",
    "User",
]
