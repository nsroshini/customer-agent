"""Phase 9 (approved decisions): tamper-evident audit chain, lockout-DoS mitigation,
rate-limit responses that leak nothing, and the reverse-proxy client-IP requirement."""

import logging
import threading
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.db.session import SessionLocal
from app.main import app
from app.models import AuditLog, LoginSource, User
from app.models.types import RoleName
from app.security import audit, audit_chain
from app.services import auth_service
from tests.conftest import PASSWORD

# --- Audit hash chain ---------------------------------------------------------------------


def _write(db, n: int, action: str = "test.event") -> None:  # noqa: ANN001
    for i in range(n):
        audit.record(db, action, "success", details={"i": i})


def test_records_are_sealed_and_verify(db) -> None:  # noqa: ANN001
    _write(db, 5)
    rows = db.scalars(select(AuditLog).order_by(AuditLog.chain_seq)).all()
    assert [r.chain_seq for r in rows] == [1, 2, 3, 4, 5]
    assert rows[0].prev_hash == audit_chain.GENESIS
    assert all(b.prev_hash == a.row_hash for a, b in zip(rows, rows[1:], strict=False))
    report = audit_chain.verify(db)
    assert report.ok and report.checked == 5 and report.unsealed == 0
    assert report.head_seq == 5 and report.head_hash == rows[-1].row_hash


def test_uncommitted_records_are_sealed_later(db) -> None:  # noqa: ANN001
    audit.record(db, "deferred", "success", commit=False)
    db.commit()
    assert db.scalar(select(AuditLog.chain_seq)) is None  # not sealed yet
    audit.record(db, "next", "success")  # the next committed record seals both
    assert audit_chain.verify(db).ok
    assert audit_chain.verify(db).checked == 2


def test_pre_existing_unsealed_rows_are_adopted(db) -> None:  # noqa: ANN001
    """Rows from before the migration (no hash) are chained by the first seal."""
    db.add_all([AuditLog(action="legacy", outcome="success") for _ in range(3)])
    db.commit()
    assert audit_chain.seal(db) == 3
    assert audit_chain.verify(db).ok


def _tamper(db, sql: str, **params) -> None:  # noqa: ANN001, ANN003
    db.execute(text(sql), params)
    db.commit()
    db.expire_all()


def test_edited_row_is_detected(db) -> None:  # noqa: ANN001
    _write(db, 4)
    _tamper(db, "UPDATE audit_logs SET outcome = 'failure' WHERE chain_seq = 2")
    report = audit_chain.verify(db)
    assert not report.ok
    assert {"problem": "hash_mismatch", "seq": 2} == {
        k: report.problems[0][k] for k in ("problem", "seq")
    }


def test_edited_details_are_detected(db) -> None:  # noqa: ANN001
    _write(db, 3)
    _tamper(db, "UPDATE audit_logs SET details_json = '{\"i\": 99}' WHERE chain_seq = 3")
    assert [p["problem"] for p in audit_chain.verify(db).problems] == ["hash_mismatch"]


def test_deleted_row_is_detected(db) -> None:  # noqa: ANN001
    _write(db, 5)
    _tamper(db, "DELETE FROM audit_logs WHERE chain_seq = 3")
    kinds = {p["problem"] for p in audit_chain.verify(db).problems}
    assert {"sequence_gap", "broken_link"} <= kinds


def test_reordered_rows_are_detected(db) -> None:  # noqa: ANN001
    _write(db, 3)
    _tamper(db, "UPDATE audit_logs SET chain_seq = -1 WHERE chain_seq = 1")
    _tamper(db, "UPDATE audit_logs SET chain_seq = 1 WHERE chain_seq = 2")
    _tamper(db, "UPDATE audit_logs SET chain_seq = 2 WHERE chain_seq = -1")
    assert not audit_chain.verify(db).ok


def test_forged_row_without_key_is_detected(db) -> None:  # noqa: ANN001
    """An attacker with DB access but not the key cannot extend the chain convincingly."""
    import hashlib

    _write(db, 2)
    head = db.scalars(select(AuditLog).order_by(AuditLog.chain_seq.desc())).first()
    fake = hashlib.sha256(b"attacker guess").hexdigest()
    _tamper(
        db,
        "INSERT INTO audit_logs (created_at, action, outcome, chain_seq, prev_hash, row_hash) "
        "VALUES (:t, 'auth.login', 'success', 3, :prev, :h)",
        t=datetime.now(UTC).replace(tzinfo=None),
        prev=head.row_hash,
        h=fake,
    )
    assert [p["problem"] for p in audit_chain.verify(db).problems] == ["hash_mismatch"]


def test_tail_truncation_needs_an_external_anchor(db) -> None:  # noqa: ANN001
    _write(db, 5)
    anchor = audit_chain.verify(db)
    _tamper(db, "DELETE FROM audit_logs WHERE chain_seq >= 4")
    # Documented limitation: without an anchor, removing the newest rows looks consistent...
    assert audit_chain.verify(db).ok
    # ...but it is caught against a head recorded outside the database.
    report = audit_chain.verify(db, anchor_seq=anchor.head_seq, anchor_hash=anchor.head_hash)
    assert [p["problem"] for p in report.problems] == ["anchor_missing"]


def test_concurrent_writers_keep_one_unbroken_chain() -> None:
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        try:
            with SessionLocal() as s:
                for i in range(10):
                    audit.record(s, "concurrent", "success", details={"w": n, "i": i})
        except BaseException as exc:  # a thread's exception is otherwise lost  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    with SessionLocal() as s:
        audit_chain.seal(s)
        report = audit_chain.verify(s)
    assert report.ok and report.checked == 80 and report.unsealed == 0


def test_verify_endpoint(client, make_user, login, db) -> None:  # noqa: ANN001
    make_user("admin@example.com", RoleName.ADMIN)
    h = login("admin@example.com")
    r = client.get("/api/admin/audit-logs/verify", headers=h).json()
    assert r["ok"] is True and r["checked"] >= 1 and len(r["head_hash"]) == 64
    anchored = client.get(
        "/api/admin/audit-logs/verify",
        headers=h,
        params={"anchor_seq": r["head_seq"], "anchor_hash": r["head_hash"]},
    ).json()
    assert anchored["ok"] is True
    _tamper(db, "UPDATE audit_logs SET action = 'x' WHERE chain_seq = 1")
    bad = client.get("/api/admin/audit-logs/verify", headers=h).json()
    assert bad["ok"] is False and bad["problems"][0]["problem"] == "hash_mismatch"
    # The verification itself is audited (with counts only).
    last = db.scalars(select(AuditLog).order_by(AuditLog.id.desc())).first()
    assert last.action == "audit.verify" and last.outcome == "failure"
    # Bad anchor input is rejected by validation.
    r = client.get("/api/admin/audit-logs/verify", headers=h, params={"anchor_hash": "zz"})
    assert r.status_code == 422


def test_audit_listing_shows_chain_position(client, make_user, login) -> None:  # noqa: ANN001
    make_user("admin@example.com", RoleName.ADMIN)
    rows = client.get("/api/admin/audit-logs", headers=login("admin@example.com")).json()
    assert all(r["chain_seq"] and len(r["row_hash"]) == 64 for r in rows)


# --- Lockout: one attacker cannot lock the owner out -------------------------------------


def _client(ip: str) -> TestClient:
    return TestClient(app, client=(ip, 50000))


def _login(c: TestClient, email: str, password: str):  # noqa: ANN202
    return c.post("/api/auth/login", json={"email": email, "password": password})


@pytest.fixture
def alice(make_user) -> User:  # noqa: ANN001
    return make_user("alice@example.com")


def test_failures_from_one_source_do_not_lock_the_owner(alice) -> None:  # noqa: ANN001
    attacker, owner = _client("203.0.113.9"), _client("198.51.100.7")
    for _ in range(5):
        assert _login(attacker, "alice@example.com", "wrong-guess").status_code == 401
    # The attacker's source is locked, even with the right password...
    assert _login(attacker, "alice@example.com", PASSWORD).status_code == 401
    # ...but the owner, from their own address, signs in normally.
    assert _login(owner, "alice@example.com", PASSWORD).status_code == 200


def test_distributed_guessing_enables_protected_mode(alice, db) -> None:  # noqa: ANN001
    home = _client("198.51.100.7")
    assert _login(home, "alice@example.com", PASSWORD).status_code == 200  # known source
    for i in range(20):  # 20 failures from 20 addresses: no single source is locked
        assert (
            _login(_client(f"203.0.113.{i + 1}"), "alice@example.com", "guess").status_code == 401
        )
    db.refresh(alice)
    assert alice.locked_until is not None  # protected mode
    # A new address is refused even with the correct password (no more guessing from new IPs)...
    assert _login(_client("192.0.2.50"), "alice@example.com", PASSWORD).status_code == 401
    # ...while the owner's known device still works.
    assert _login(home, "alice@example.com", PASSWORD).status_code == 200
    # Protected mode is not lifted early by that success.
    db.refresh(alice)
    assert alice.locked_until is not None and alice.locked_until > datetime.now(UTC)


def test_protected_mode_expires(alice, db) -> None:  # noqa: ANN001
    alice.locked_until = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert _login(_client("192.0.2.51"), "alice@example.com", PASSWORD).status_code == 200


def test_denials_look_exactly_like_wrong_passwords(alice, monkeypatch) -> None:  # noqa: ANN001
    calls = []
    real = auth_service.verify_password
    monkeypatch.setattr(auth_service, "verify_password", lambda p, h: calls.append(h) or real(p, h))
    wrong = _login(_client("192.0.2.1"), "alice@example.com", "wrong-guess")
    unknown = _login(_client("192.0.2.2"), "nobody@example.com", "wrong-guess")
    attacker = _client("203.0.113.77")
    for _ in range(5):
        _login(attacker, "alice@example.com", "wrong-guess")
    calls.clear()
    locked = _login(attacker, "alice@example.com", PASSWORD)
    assert calls == [None]  # a dummy hash was still verified: no timing difference
    for r in (unknown, locked):
        assert (r.status_code, r.json(), r.headers.get("www-authenticate")) == (
            wrong.status_code,
            wrong.json(),
            wrong.headers.get("www-authenticate"),
        )


def test_sources_are_stored_as_keyed_hashes_not_ips(alice, db, caplog) -> None:  # noqa: ANN001
    caplog.set_level(logging.DEBUG)
    _login(_client("203.0.113.55"), "alice@example.com", "wrong-guess")
    row = db.scalars(select(LoginSource)).one()
    assert "203.0.113.55" not in row.source and len(row.source) == 64
    assert row.source == auth_service.source_key("203.0.113.55")
    details = " ".join(str(a.details_json) for a in db.scalars(select(AuditLog)))
    assert "203.0.113.55" not in details and "alice@example.com" not in details
    assert "203.0.113.55" not in caplog.text


def test_denied_attempts_do_not_grow_the_table(alice, db) -> None:  # noqa: ANN001
    alice.locked_until = datetime.now(UTC) + timedelta(minutes=10)  # protected mode
    db.commit()
    for i in range(5):
        _login(_client(f"192.0.2.{100 + i}"), "alice@example.com", PASSWORD)
    assert db.scalar(select(func.count()).select_from(LoginSource)) == 0


# --- Rate-limit responses reveal nothing -------------------------------------------------


def test_rate_limit_response_is_generic(client, alice, db, caplog) -> None:  # noqa: ANN001
    caplog.set_level(logging.DEBUG)
    for _ in range(10):
        _login(client, "alice@example.com", "wrong-guess")
    audit_rows = db.scalar(select(func.count()).select_from(AuditLog))
    existing = _login(client, "alice@example.com", PASSWORD)
    missing = _login(client, "nobody@example.com", "x")
    for r in (existing, missing):
        assert r.status_code == 429
        assert r.json() == {"detail": "Too many requests. Please wait and try again."}
        assert 1 <= int(r.headers["retry-after"]) <= 60
        leaked = {k for k in r.headers if k.startswith(("x-ratelimit", "x-forwarded", "x-real-ip"))}
        assert not leaked
    # Identical whether or not the account exists, and refused before any password check
    # or audit write (no work, no signal).
    assert existing.json() == missing.json()
    assert db.scalar(select(func.count()).select_from(AuditLog)) == audit_rows
    log = caplog.text
    assert "testclient" not in log and "alice" not in log and "nobody" not in log


def test_user_rate_limit_is_generic_too(client, make_user, make_order, login) -> None:  # noqa: ANN001
    u = make_user("t@example.com")
    make_order(u, "ORD-40001")
    h = login("t@example.com")
    for _ in range(20):
        client.get("/api/orders/ORD-40001/tracking", headers=h)
    r = client.get("/api/orders/ORD-40001/tracking", headers=h)
    assert r.status_code == 429
    assert r.json() == {"detail": "Too many requests. Please wait and try again."}
    assert "ORD-40001" not in r.text and str(u.id) not in r.text


# --- Reverse proxy: which address counts as the client ------------------------------------


def _echo_app(trusted: str):  # noqa: ANN202
    async def echo(scope, receive, send) -> None:  # noqa: ANN001
        body = (scope.get("client") or ("?", 0))[0].encode()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": body})

    return ProxyHeadersMiddleware(echo, trusted_hosts=trusted)


def test_forwarded_for_is_used_only_from_a_trusted_proxy() -> None:
    """Documents the deployment requirement (SECURITY.md): uvicorn must trust exactly the proxy."""
    via_proxy = TestClient(_echo_app("10.0.0.5"), client=("10.0.0.5", 1))
    direct = TestClient(_echo_app("10.0.0.5"), client=("198.51.100.20", 1))
    spoof = {"x-forwarded-for": "1.2.3.4"}
    assert via_proxy.get("/", headers=spoof).text == "1.2.3.4"  # real client from the proxy
    assert direct.get("/", headers=spoof).text == "198.51.100.20"  # spoofing ignored
    # A proxy that appends: the right-most address the proxy saw is used, not the forged one.
    chained = via_proxy.get("/", headers={"x-forwarded-for": "6.6.6.6, 198.51.100.30"})
    assert chained.text == "198.51.100.30"
