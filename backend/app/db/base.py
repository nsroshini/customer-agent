"""Declarative base class that every SQLAlchemy model will inherit from (Phase 2)."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
