"""The Alembic migration must build the same schema as the models, plus the role rows."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.db.base import Base
from app.db.session import engine

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def test_upgrade_head_matches_models_and_seeds_roles() -> None:
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config(str(ALEMBIC_INI))
    command.upgrade(cfg, "head")
    command.check(cfg)  # raises if models and migrations have drifted apart

    with engine.connect() as conn:
        roles = conn.execute(text("SELECT name FROM roles ORDER BY id")).scalars().all()
    assert roles == ["customer", "support_agent", "admin"]

    with engine.begin() as conn:
        conn.execute(text("DROP TABLE alembic_version"))
