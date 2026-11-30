import pytest
from sqlalchemy import select

from app.models import AuditLog
from app.models.types import RoleName


@pytest.fixture
def two_customers(make_user, make_order):
    alice = make_user("alice@example.com")
    bob = make_user("bob@example.com")
    make_order(alice, "ORD-10001")
    make_order(alice, "ORD-10002")
    make_order(bob, "ORD-20001")
    return alice, bob


@pytest.mark.parametrize("path", ["/api/orders", "/api/orders/ORD-10001", "/api/admin/audit-logs"])
def test_protected_routes_require_authentication(client, path) -> None:
    assert client.get(path).status_code == 401


def test_customer_lists_only_own_orders(client, two_customers, login) -> None:
    r = client.get("/api/orders", headers=login("alice@example.com"))
    assert r.status_code == 200
    assert sorted(o["order_number"] for o in r.json()) == ["ORD-10001", "ORD-10002"]


def test_customer_reads_own_order_without_internal_ids(client, two_customers, login) -> None:
    r = client.get("/api/orders/ORD-10001", headers=login("alice@example.com"))
    assert r.status_code == 200
    body = r.json()
    assert body["order_number"] == "ORD-10001"
    assert body["items"][0]["sku"] == "TEST-1"
    assert "user_id" not in body and "id" not in body


def test_other_customers_order_looks_like_it_does_not_exist(
    client, two_customers, login, db
) -> None:
    headers = login("alice@example.com")
    someone_elses = client.get("/api/orders/ORD-20001", headers=headers)
    nonexistent = client.get("/api/orders/ORD-99999", headers=headers)
    assert someone_elses.status_code == nonexistent.status_code == 404
    assert someone_elses.json() == nonexistent.json()

    denied = db.scalars(
        select(AuditLog).where(AuditLog.action == "order.read", AuditLog.outcome == "denied")
    ).all()
    assert [d.resource_id for d in denied] == ["ORD-20001"]


@pytest.mark.parametrize("role", [RoleName.SUPPORT_AGENT, RoleName.ADMIN])
def test_staff_can_read_any_order(client, two_customers, make_user, login, role) -> None:
    make_user("staff@example.com", role)
    r = client.get("/api/orders/ORD-20001", headers=login("staff@example.com"))
    assert r.status_code == 200


@pytest.mark.parametrize("bad", ["ORD-1' OR '1'='1", "ORD-1;DROP TABLE orders", "10001", "ORD-1"])
def test_order_number_format_is_validated(client, two_customers, login, bad) -> None:
    r = client.get(f"/api/orders/{bad}", headers=login("alice@example.com"))
    assert r.status_code in (404, 422)  # 404 when the path itself cannot match the route
    assert client.get("/api/orders", headers=login("alice@example.com")).status_code == 200


@pytest.mark.parametrize(
    ("role", "expected"),
    [(RoleName.CUSTOMER, 403), (RoleName.SUPPORT_AGENT, 403), (RoleName.ADMIN, 200)],
)
def test_admin_endpoint_rbac(client, make_user, login, db, role, expected) -> None:
    make_user("user@example.com", role)
    r = client.get("/api/admin/audit-logs", headers=login("user@example.com"))
    assert r.status_code == expected
    if expected == 403:
        assert db.scalar(select(AuditLog).where(AuditLog.action == "authz.denied")) is not None
