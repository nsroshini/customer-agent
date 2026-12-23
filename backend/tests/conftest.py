"""Test configuration: a throwaway SQLite file, recreated for every test."""

import os
import shutil
import tempfile
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

# Must run before `app` is imported, because the engine and settings are created at import time.
# One database per test process: two pytest runs at the same time (an IDE run beside a terminal
# run) shared a fixed file before, and each dropped the other's tables between tests.
_test_dir = Path(tempfile.mkdtemp(prefix="csa_test_"))
_test_db = _test_dir / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_test_db.as_posix()}"
os.environ["ENVIRONMENT"] = "test"
os.environ["JWT_SECRET_KEY"] = "test-only-secret-key-that-is-at-least-32-chars"
os.environ["SYNC_WORKER_ENABLED"] = "false"  # tests drive the outbox directly
os.environ["REMOTE_BASE_URL"] = "http://127.0.0.1:9"  # discard port: never a real service
os.environ["CHROMA_DIR"] = (_test_dir / "chroma").as_posix()  # never the real knowledge base
os.environ.pop("CHROMA_HOST", None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import app.models  # noqa: E402, F401
from app.api.health import knowledge_base_status  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.integrations.remote import RemoteServices, get_remote_services  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402
from app.models import Order, OrderItem, Product, Role, User  # noqa: E402
from app.models.types import OrderStatus, RoleName  # noqa: E402
from app.security.passwords import hash_password  # noqa: E402
from app.security.ratelimit import limiter  # noqa: E402
from tests.fakes import offline_remote  # noqa: E402

PASSWORD = "correct-horse-battery"
_PASSWORD_HASH = hash_password(PASSWORD)  # hash once: Argon2 is deliberately slow


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    engine.dispose()
    shutil.rmtree(_test_dir, ignore_errors=True)


@pytest.fixture(autouse=True)
def fresh_schema() -> Iterator[None]:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        db.add_all([Role(id=i, name=name) for i, name in enumerate(RoleName, start=1)])
        db.commit()
    yield


@pytest.fixture
def db() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session


@pytest.fixture(autouse=True)
def fresh_rate_limits() -> Iterator[None]:
    """Each test starts with empty rate-limit counters (the limiter is process-wide)."""
    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture(autouse=True)
def remote_override() -> Iterator[dict[str, RemoteServices | None]]:
    """API requests use an offline remote by default (no network, no slow connect attempts).
    Tests that need the mock service set holder["remote"]."""
    holder: dict[str, RemoteServices | None] = {"remote": offline_remote()}
    fastapi_app.dependency_overrides[get_remote_services] = lambda: holder["remote"]
    yield holder
    fastapi_app.dependency_overrides.pop(get_remote_services, None)


@pytest.fixture(autouse=True)
def knowledge_base_ok() -> Iterator[None]:
    """Readiness reports the knowledge base as reachable without opening a store; the tests
    of the real check (test_vector_store_outage.py) remove this override."""
    fastapi_app.dependency_overrides[knowledge_base_status] = lambda: "ok"
    yield
    fastapi_app.dependency_overrides.pop(knowledge_base_status, None)


@pytest.fixture
def client() -> TestClient:
    return TestClient(fastapi_app)


@pytest.fixture
def make_user(db: Session) -> Callable[..., User]:
    def _make(email: str, role: RoleName = RoleName.CUSTOMER, *, is_active: bool = True) -> User:
        role_row = db.query(Role).filter_by(name=role).one()
        user = User(
            email=email,
            full_name=email.split("@")[0].title(),
            password_hash=_PASSWORD_HASH,
            role=role_row,
            is_active=is_active,
        )
        db.add(user)
        db.commit()
        return user

    return _make


@pytest.fixture
def make_order(db: Session) -> Callable[[User, str], Order]:
    def _make(owner: User, order_number: str) -> Order:
        product = db.query(Product).filter_by(sku="TEST-1").one_or_none()
        if product is None:
            product = Product(sku="TEST-1", name="Test Product", category="test", price_cents=1000)
            db.add(product)
            db.flush()
        order = Order(
            order_number=order_number,
            user_id=owner.id,
            status=OrderStatus.SHIPPED,
            placed_at=datetime.now(UTC),
            total_cents=1000,
            ship_city="Chennai",
            ship_country="IN",
            items=[OrderItem(product_id=product.id, quantity=1, unit_price_cents=1000)],
        )
        db.add(order)
        db.commit()
        return order

    return _make


@pytest.fixture
def login(client: TestClient) -> Callable[[str], dict[str, str]]:
    """Log in and return the Authorization header."""

    def _login(email: str, password: str = PASSWORD) -> dict[str, str]:
        response = client.post("/api/auth/login", json={"email": email, "password": password})
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return _login
