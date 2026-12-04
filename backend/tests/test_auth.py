from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy import select

from app.models import AuditLog, LoginSource, User
from app.models.types import RoleName
from tests.conftest import PASSWORD

SECRET = "test-only-secret-key-that-is-at-least-32-chars"


# ---------- registration ----------


def test_register_creates_customer_without_exposing_hash(client, db) -> None:
    r = client.post(
        "/api/auth/register",
        json={"email": "  New.User@Example.com ", "password": PASSWORD, "full_name": "New User"},
    )
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == "new.user@example.com"  # normalised
    assert body["role_name"] == "customer"
    assert "password" not in r.text and "hash" not in r.text

    stored = db.scalar(select(User).where(User.email == "new.user@example.com"))
    assert stored.password_hash.startswith("$argon2id$")
    assert PASSWORD not in stored.password_hash


def test_register_cannot_choose_role(client) -> None:
    r = client.post(
        "/api/auth/register",
        json={"email": "x@example.com", "password": PASSWORD, "full_name": "X", "role": "admin"},
    )
    assert r.status_code == 422


def test_register_rejects_duplicate_email_case_insensitively(client, make_user) -> None:
    make_user("dup@example.com")
    r = client.post(
        "/api/auth/register",
        json={"email": "DUP@example.com", "password": PASSWORD, "full_name": "Dup"},
    )
    assert r.status_code == 409


def test_register_rejects_short_password_and_bad_email(client) -> None:
    short = {"email": "a@example.com", "password": "short", "full_name": "A"}
    bad_email = {"email": "not-an-email", "password": PASSWORD, "full_name": "A"}
    assert client.post("/api/auth/register", json=short).status_code == 422
    assert client.post("/api/auth/register", json=bad_email).status_code == 422


# ---------- login ----------


def test_login_and_me(client, make_user, login) -> None:
    make_user("alice@example.com")
    r = client.get("/api/auth/me", headers=login("alice@example.com"))
    assert r.status_code == 200
    assert r.json()["email"] == "alice@example.com"


def test_login_failures_are_indistinguishable(client, make_user) -> None:
    make_user("alice@example.com")
    wrong_pw = client.post(
        "/api/auth/login", json={"email": "alice@example.com", "password": "wrong-password"}
    )
    no_user = client.post(
        "/api/auth/login", json={"email": "ghost@example.com", "password": "wrong-password"}
    )
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json() == {"detail": "Invalid email or password"}


def test_account_locks_after_repeated_failures(client, make_user, db) -> None:
    user = make_user("alice@example.com")
    for _ in range(5):
        client.post("/api/auth/login", json={"email": "alice@example.com", "password": "nope-nope"})

    # Even the correct password is refused while locked.
    r = client.post("/api/auth/login", json={"email": "alice@example.com", "password": PASSWORD})
    assert r.status_code == 401

    # Once the lock expires, the correct password works again. (Phase 9: the lock belongs to
    # the failing source, so that is where it expires.)
    src = db.scalars(select(LoginSource).where(LoginSource.user_id == user.id)).one()
    assert src.locked_until is not None
    src.locked_until = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    r = client.post("/api/auth/login", json={"email": "alice@example.com", "password": PASSWORD})
    assert r.status_code == 200


def test_inactive_user_cannot_log_in(client, make_user) -> None:
    make_user("gone@example.com", is_active=False)
    r = client.post("/api/auth/login", json={"email": "gone@example.com", "password": PASSWORD})
    assert r.status_code == 401


def test_audit_log_never_contains_password_or_full_email(client, make_user, db) -> None:
    make_user("alice@example.com")
    client.post(
        "/api/auth/login", json={"email": "alice@example.com", "password": "Secret-Guess-1"}
    )
    logs = db.scalars(select(AuditLog).where(AuditLog.action == "auth.login")).all()
    assert logs and logs[-1].outcome == "failure"
    dumped = str([log.details_json for log in logs])
    assert "Secret-Guess-1" not in dumped
    assert "alice@example.com" not in dumped
    assert "a***@example.com" in dumped


# ---------- tokens ----------


def test_logout_revokes_token(client, make_user, login) -> None:
    make_user("alice@example.com")
    headers = login("alice@example.com")
    assert client.post("/api/auth/logout", headers=headers).status_code == 204
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def _token(user_id: int, **overrides) -> str:
    now = datetime.now(UTC)
    claims = {"sub": str(user_id), "role": "admin", "jti": "x" * 32, "iat": now}
    claims["exp"] = now + timedelta(minutes=5)
    claims.update(overrides)
    return jwt.encode(claims, SECRET, algorithm="HS256")


def test_rejects_expired_forged_and_malformed_tokens(client, make_user) -> None:
    user = make_user("alice@example.com")
    expired = _token(user.id, exp=datetime.now(UTC) - timedelta(seconds=1))
    forged = jwt.encode(
        {
            "sub": str(user.id),
            "jti": "y" * 32,
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        "attacker-key-attacker-key-attacker-key",
        algorithm="HS256",
    )
    unsigned = jwt.encode(
        {"sub": str(user.id), "jti": "z", "iat": 0, "exp": 9999999999}, "", algorithm="none"
    )
    for token in (expired, forged, unsigned, "not.a.jwt", ""):
        r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401, token


def test_role_claim_in_token_is_not_trusted(client, make_user) -> None:
    """A valid token claiming 'admin' for a customer must not grant admin access:
    the role is always re-read from the database."""
    customer = make_user("alice@example.com", RoleName.CUSTOMER)
    token = _token(customer.id, role="admin")
    r = client.get("/api/admin/audit-logs", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403
