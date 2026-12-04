"""Phase 8: connectivity, mock remote services, persistent sync queue, live vs stored status."""

import time
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models import AuditLog, Order, SupportTicket, SyncOutbox
from app.models.types import DataSource, OrderStatus, OutboxStatus, RoleName, SyncState, utcnow
from app.services import tickets, tracking
from app.services.delivery import describe_status
from app.services.tickets import TicketCategory
from app.sync import outbox
from app.sync.worker import SyncWorker
from app.tools import ToolContext, run_tool
from mock_remote.app import create_app as create_mock_app
from tests.fakes import MockRemote, offline_remote


@pytest.fixture
def mock(tmp_path: Path) -> MockRemote:
    m = MockRemote(tmp_path / "mock_remote")
    assert m.monitor.is_online()
    return m


@pytest.fixture
def customer(make_user):  # noqa: ANN001, ANN201
    return make_user("cust@example.com")


def _ticket(db: Session, user, order=None, summary="Parcel missing", key=None):  # noqa: ANN001, ANN202
    ticket, _ = tickets.create_ticket(
        db,
        user,
        category=TicketCategory.ORDER_ISSUE,
        summary=summary,
        order=order,
        idempotency_key=key,
    )
    return ticket


def _item(db: Session) -> SyncOutbox:
    db.expire_all()
    return db.scalars(select(SyncOutbox)).one()


def _settings(**update):  # noqa: ANN003, ANN202
    return get_settings().model_copy(update=update)


# --- Mock remote service ------------------------------------------------------------------


def _payload(number: str = "TKT-0000000A") -> dict:
    return {
        "ticket_number": number,
        "category": "order_issue",
        "priority": "medium",
        "summary": "x",
        "order_number": None,
        "customer_ref": "user-1",
        "created_at": "2026-01-01T00:00:00+00:00",
    }


def test_mock_helpdesk_is_idempotent_and_persistent(tmp_path: Path) -> None:
    m = MockRemote(tmp_path)
    headers = {"Idempotency-Key": "ticket:TKT-0000000A"}
    first = m.http.post("/helpdesk/tickets", json=_payload(), headers=headers)
    again = m.http.post("/helpdesk/tickets", json=_payload(), headers=headers)
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["remote_id"] == again.json()["remote_id"] == "HD-00001"
    changed = {**_payload(), "summary": "different"}
    assert m.http.post("/helpdesk/tickets", json=changed, headers=headers).status_code == 409
    # A restarted mock remembers the key.
    restarted = MockRemote(tmp_path)
    assert restarted.http.post("/helpdesk/tickets", json=_payload(), headers=headers).json() == {
        "remote_id": "HD-00001",
        "created": False,
    }
    assert len(restarted.helpdesk_tickets()) == 1


def test_mock_rejects_missing_key_and_unknown_fields(mock: MockRemote) -> None:
    assert mock.http.post("/helpdesk/tickets", json=_payload()).status_code == 422
    bad = {**_payload(), "email": "a@b.c"}
    r = mock.http.post("/helpdesk/tickets", json=bad, headers={"Idempotency-Key": "key-12345"})
    assert r.status_code == 422


def test_mock_fault_modes(mock: MockRemote) -> None:
    mock.mode("error")
    assert mock.http.get("/health").status_code == 200
    assert mock.http.get("/shipping/track/ORD-10002").status_code == 500
    mock.mode("down")
    assert mock.http.get("/health").status_code == 503


# --- Connectivity monitor -----------------------------------------------------------------


def test_offline_remote_reports_offline_without_raising() -> None:
    remote = offline_remote()
    assert remote.monitor.is_online() is False
    assert remote.monitor.snapshot()["online"] is False


def test_monitor_caches_then_reprobes_after_ttl(mock: MockRemote) -> None:
    mock.mode("down")
    assert mock.monitor.is_online() is True  # cached result within the TTL: no probe
    mock.tick()
    assert mock.monitor.is_online() is False  # TTL expired: probed, service is down
    mock.mode("ok")
    mock.tick()
    assert mock.monitor.is_online() is True


def test_forced_probe_ignores_cached_offline_state(mock: MockRemote) -> None:
    mock.monitor.record_failure()  # e.g. the last call got a 500
    assert mock.monitor.is_online() is False  # cached
    assert mock.monitor.is_online(force=True) is True  # admin "Sync now": checks again


def test_admin_sync_now_rechecks_connectivity(
    client, login, make_user, customer, db, remote_override, mock
) -> None:  # noqa: ANN001, E501
    make_user("admin@example.com", RoleName.ADMIN)
    _ticket(db, customer)
    remote_override["remote"] = mock.remote
    mock.monitor.record_failure()  # cached "offline" from an earlier failure; service is fine now
    r = client.post("/api/admin/sync/run", headers=login("admin@example.com")).json()
    assert r["online"] is True and r["sent"] == 1


def test_failed_call_marks_offline_immediately(mock: MockRemote) -> None:
    mock.fail_next(1, httpx.ConnectError)
    with pytest.raises(Exception, match="ConnectError"):
        mock.remote.track("ORD-10002")
    assert mock.monitor.is_online() is False  # later calls fail fast, without network I/O


# --- Outbox: offline, online, retry, failure ----------------------------------------------


def test_ticket_is_queued_in_the_same_transaction(db: Session, customer) -> None:  # noqa: ANN001
    ticket = _ticket(db, customer)
    item = _item(db)
    assert ticket.sync_state is SyncState.PENDING
    assert item.status is OutboxStatus.PENDING
    assert item.idempotency_key == f"ticket:{ticket.ticket_number}"
    assert item.payload_json["customer_ref"] == f"user-{customer.id}"
    assert "cust@example.com" not in str(item.payload_json)  # no PII sent to the helpdesk


def test_offline_run_keeps_items_and_uses_no_attempts(db: Session, customer) -> None:  # noqa: ANN001
    _ticket(db, customer)
    report = outbox.run_once(db, offline_remote())
    item = _item(db)
    assert report.online is False and report.sent == 0
    assert (item.status, item.attempts) == (OutboxStatus.PENDING, 0)


def test_online_run_syncs_ticket(db: Session, customer, mock: MockRemote, make_order) -> None:  # noqa: ANN001
    order = make_order(customer, "ORD-20001")
    ticket = _ticket(db, customer, order)
    report = outbox.run_once(db, mock.remote)
    db.refresh(ticket)
    assert (report.sent, report.failed) == (1, 0)
    assert ticket.sync_state is SyncState.SYNCED and ticket.remote_id == "HD-00001"
    assert _item(db).status is OutboxStatus.DONE
    assert mock.helpdesk_tickets() == [
        {"remote_id": "HD-00001", "ticket_number": ticket.ticket_number}
    ]
    # Running again sends nothing: done items are not resent.
    assert outbox.run_once(db, mock.remote).sent == 0
    assert len(mock.helpdesk_tickets()) == 1


def test_timeout_retries_with_backoff(db: Session, customer, mock: MockRemote) -> None:  # noqa: ANN001
    _ticket(db, customer)
    now = utcnow()
    mock.fail_next(1, httpx.ReadTimeout)
    report = outbox.run_once(db, mock.remote, now=now)
    item = _item(db)
    assert (report.retry_later, item.status, item.attempts) == (1, OutboxStatus.PENDING, 1)
    assert item.last_error == "ReadTimeout"
    assert item.next_attempt_at == now + timedelta(seconds=30)

    mock.tick()  # connectivity is re-checked; the service answers again
    assert outbox.run_once(db, mock.remote, now=now + timedelta(seconds=10)).sent == 0  # not due
    assert outbox.run_once(db, mock.remote, now=now + timedelta(seconds=31)).sent == 1
    assert _item(db).status is OutboxStatus.DONE


def test_backoff_is_capped() -> None:
    assert [outbox.backoff_seconds(n) for n in (1, 2, 3, 4)] == [30, 60, 120, 240]
    assert outbox.backoff_seconds(20) == 3600


def test_server_errors_end_as_failed_and_are_kept(db: Session, customer, mock: MockRemote) -> None:  # noqa: ANN001
    ticket = _ticket(db, customer)
    s = _settings(sync_max_attempts=2)
    mock.mode("error")  # /health is up, helpdesk returns 500
    now = utcnow()
    assert outbox.run_once(db, mock.remote, now=now, settings=s).retry_later == 1
    mock.tick()
    report = outbox.run_once(db, mock.remote, now=now + timedelta(hours=2), settings=s)
    item = _item(db)
    db.refresh(ticket)
    assert report.failed == 1
    assert (item.status, item.attempts, item.last_error) == (OutboxStatus.FAILED, 2, "HTTP 500")
    assert ticket.sync_state is SyncState.FAILED
    # Never deleted, never retried automatically.
    mock.mode("ok")
    mock.tick()
    assert outbox.run_once(db, mock.remote, now=now + timedelta(days=1), settings=s).sent == 0
    assert db.scalar(select(func.count()).select_from(SyncOutbox)) == 1
    # An admin retry puts it back in the queue and it then succeeds.
    assert outbox.retry_item(db, item.id, actor_user_id=customer.id) is not None
    assert outbox.run_once(db, mock.remote, settings=s).sent == 1
    db.refresh(ticket)
    assert ticket.sync_state is SyncState.SYNCED


def test_rejected_payload_fails_at_once(db: Session, customer, mock: MockRemote) -> None:  # noqa: ANN001
    _ticket(db, customer)
    item = _item(db)
    item.payload_json = {**item.payload_json, "unexpected": "field"}  # remote answers 422
    db.commit()
    report = outbox.run_once(db, mock.remote)
    item = _item(db)
    assert report.failed == 1
    assert (item.status, item.attempts, item.last_error) == (OutboxStatus.FAILED, 1, "HTTP 422")


def test_conflict_is_flagged_for_a_human(db: Session, customer, mock: MockRemote) -> None:  # noqa: ANN001
    ticket = _ticket(db, customer)
    key = _item(db).idempotency_key
    other = {**_item(db).payload_json, "summary": "someone else's data"}
    assert (
        mock.http.post(
            "/helpdesk/tickets", json=other, headers={"Idempotency-Key": key}
        ).status_code
        == 201
    )
    report = outbox.run_once(db, mock.remote)
    db.refresh(ticket)
    assert report.conflicts == 1
    assert _item(db).status is OutboxStatus.CONFLICT
    assert ticket.sync_state is SyncState.CONFLICT
    assert db.scalar(select(AuditLog).where(AuditLog.action == "sync.item")).outcome == "failure"


def test_service_dropping_mid_batch_stops_the_run(db: Session, customer, mock: MockRemote) -> None:  # noqa: ANN001
    for i in range(3):
        _ticket(db, customer, summary=f"issue {i}", key=f"k-{i}")
    mock.fail_next(1, httpx.ConnectError)
    report = outbox.run_once(db, mock.remote)
    statuses = [i.status for i in db.scalars(select(SyncOutbox).order_by(SyncOutbox.id))]
    assert report.retry_later == 1 and report.sent == 0  # stopped after the first failure
    assert statuses == [OutboxStatus.PENDING] * 3
    assert [i.attempts for i in db.scalars(select(SyncOutbox).order_by(SyncOutbox.id))] == [1, 0, 0]


# --- Duplicates and restarts --------------------------------------------------------------


def test_same_idempotency_key_queues_once(db: Session, customer) -> None:  # noqa: ANN001
    _ticket(db, customer, key="chat-turn-1")
    _ticket(db, customer, key="chat-turn-1")
    assert db.scalar(select(func.count()).select_from(SyncOutbox)) == 1


def test_crash_after_send_does_not_duplicate(db: Session, customer, mock: MockRemote) -> None:  # noqa: ANN001
    """The process sent the ticket, the helpdesk created it, then we crashed before marking it
    done. On restart the lease expires, the item is resent with the same key, and the helpdesk
    returns the existing ticket instead of creating a second one."""
    ticket = _ticket(db, customer)
    item = _item(db)
    remote_id = mock.remote.create_helpdesk_ticket(item.payload_json, item.idempotency_key)
    stale = utcnow() - timedelta(hours=1)
    item.status, item.attempts, item.updated_at = OutboxStatus.IN_PROGRESS, 1, stale
    db.commit()

    report = outbox.run_once(db, mock.remote)
    db.refresh(ticket)
    assert (report.recovered, report.sent) == (1, 1)
    assert ticket.remote_id == remote_id
    assert len(mock.helpdesk_tickets()) == 1


def test_fresh_in_progress_item_is_not_taken_over(db: Session, customer, mock: MockRemote) -> None:  # noqa: ANN001
    _ticket(db, customer)
    item = _item(db)
    item.status, item.updated_at = OutboxStatus.IN_PROGRESS, utcnow()  # another worker has it
    db.commit()
    report = outbox.run_once(db, mock.remote)
    assert (report.recovered, report.sent) == (0, 0)
    assert mock.helpdesk_tickets() == []


def test_queue_survives_restart(customer, mock: MockRemote) -> None:  # noqa: ANN001
    with SessionLocal() as before:  # "first run": created while offline
        _ticket(before, customer)
        outbox.run_once(before, offline_remote())
    with SessionLocal() as after:  # "after restart": a new session on the same database file
        assert _item(after).status is OutboxStatus.PENDING
        assert outbox.run_once(after, mock.remote).sent == 1


def test_worker_thread_drains_queue(db: Session, customer, mock: MockRemote) -> None:  # noqa: ANN001
    _ticket(db, customer)
    worker = SyncWorker(mock.remote, interval_seconds=0.05)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and _item(db).status is not OutboxStatus.DONE:
            time.sleep(0.05)
    finally:
        worker.stop()
    assert _item(db).status is OutboxStatus.DONE
    assert len(mock.helpdesk_tickets()) == 1


# --- Live vs stored order status ----------------------------------------------------------


def _order(db: Session, make_order, customer, number: str, status: OrderStatus) -> Order:  # noqa: ANN001
    order = make_order(customer, number)
    order.status = status
    db.commit()
    return order


def test_live_refresh_updates_record(db: Session, customer, make_order, mock: MockRemote) -> None:  # noqa: ANN001
    order = _order(db, make_order, customer, "ORD-10002", OrderStatus.SHIPPED)
    now = utcnow()
    result = tracking.refresh_status(db, order, mock.remote, now)
    assert (result.live, result.changed) == (True, True)
    assert order.status is OrderStatus.OUT_FOR_DELIVERY and order.carrier == "SwiftShip"
    assert (order.status_source, order.status_synced_at) == (DataSource.REMOTE, now)
    info = describe_status(order, now, live=result.live)
    assert (info.data_source, info.as_of) == ("live", now)


def test_stored_remote_value_is_never_called_live(
    db: Session, customer, make_order, mock: MockRemote
) -> None:  # noqa: ANN001
    order = _order(db, make_order, customer, "ORD-10002", OrderStatus.SHIPPED)
    synced = utcnow() - timedelta(hours=3)
    tracking.refresh_status(db, order, mock.remote, synced)
    result = tracking.refresh_status(db, order, offline_remote(), utcnow())
    info = describe_status(order, utcnow(), live=result.live)
    assert (result.live, result.reason) == (False, "offline")
    assert order.status_source is DataSource.REMOTE  # came from the carrier earlier...
    assert (info.data_source, info.as_of) == ("local_record", synced)  # ...but is stored now


@pytest.mark.parametrize(
    ("number", "status", "reason"),
    [
        ("ORD-10002", OrderStatus.DELIVERED, "carrier_behind_record"),  # never moves backwards
        ("ORD-99999", OrderStatus.SHIPPED, "carrier_unknown"),
        ("ORD-10002", OrderStatus.PROCESSING, "not_with_carrier"),
    ],
)
def test_refresh_keeps_record(
    db: Session, customer, make_order, mock: MockRemote, number, status, reason
) -> None:  # noqa: ANN001, E501
    order = _order(db, make_order, customer, number, status)
    result = tracking.refresh_status(db, order, mock.remote, utcnow())
    assert (result.live, result.reason) == (False, reason)
    assert order.status is status and order.status_source is DataSource.LOCAL


def test_refresh_during_outage_keeps_record(
    db: Session, customer, make_order, mock: MockRemote
) -> None:  # noqa: ANN001
    order = _order(db, make_order, customer, "ORD-10002", OrderStatus.SHIPPED)
    mock.mode("error")
    assert tracking.refresh_status(db, order, mock.remote, utcnow()).reason == "unavailable"
    assert order.status is OrderStatus.SHIPPED


def test_order_status_tool_labels_source(
    db: Session, customer, make_order, mock: MockRemote
) -> None:  # noqa: ANN001
    _order(db, make_order, customer, "ORD-10002", OrderStatus.SHIPPED)
    stored = run_tool(
        "order_status",
        {"order_number": "ORD-10002"},
        ToolContext(db=db, user=customer, remote=offline_remote()),
    )
    assert stored.data["tracking"] == {"live": False, "reason": "offline"}
    assert stored.data["delivery"]["data_source"] == "local_record"
    live = run_tool(
        "order_status",
        {"order_number": "ORD-10002"},
        ToolContext(db=db, user=customer, remote=mock.remote),
    )
    assert live.data["tracking"]["live"] is True
    assert live.data["delivery"]["status"] == "out_for_delivery"


def test_reply_wording_for_live_and_stored() -> None:
    from app.agent import replies

    base = {
        "label": "Shipped",
        "explanation": "x.",
        "estimated_delivery_from": None,
        "estimated_delivery_to": None,
        "is_delayed": False,
        "next_step": None,
        "as_of": None,
    }
    live, _ = replies.order_status(
        {"order_number": "ORD-1", "delivery": {**base, "data_source": "live"}}
    )
    stored, _ = replies.order_status(
        {"order_number": "ORD-1", "delivery": {**base, "data_source": "local_record"}}
    )
    assert "Checked with the carrier just now" in live and "stored" not in live
    assert "stored order record" in stored and "just now" not in stored


# --- API -------------------------------------------------------------------------------------


def test_tracking_endpoint_offline_then_live(
    client, login, customer, make_order, remote_override, mock
) -> None:  # noqa: ANN001, E501
    make_order(customer, "ORD-10002")
    headers = login("cust@example.com")
    stored = client.get("/api/orders/ORD-10002/tracking", headers=headers).json()
    assert (stored["live"], stored["reason"]) == (False, "offline")
    assert stored["delivery"]["data_source"] == "local_record"
    remote_override["remote"] = mock.remote
    live = client.get("/api/orders/ORD-10002/tracking", headers=headers).json()
    assert live["live"] is True and live["delivery"]["data_source"] == "live"
    assert live["order"]["status"] == "out_for_delivery"


def test_tracking_endpoint_hides_other_users_orders(client, login, make_user, make_order) -> None:  # noqa: ANN001
    owner = make_user("owner@example.com")
    make_user("other@example.com")
    make_order(owner, "ORD-10002")
    r = client.get("/api/orders/ORD-10002/tracking", headers=login("other@example.com"))
    assert r.status_code == 404


def test_connectivity_endpoint(client, login, customer, db, remote_override, mock) -> None:  # noqa: ANN001
    _ticket(db, customer)
    headers = login("cust@example.com")
    assert client.get("/api/connectivity").status_code == 401
    body = client.get("/api/connectivity", headers=headers).json()
    assert (body["online"], body["pending_sync"]) == (False, 1)
    remote_override["remote"] = mock.remote
    assert client.get("/api/connectivity", headers=headers).json()["online"] is True


def test_admin_sync_endpoints(
    client, login, make_user, customer, db, remote_override, mock
) -> None:  # noqa: ANN001
    make_user("admin@example.com", RoleName.ADMIN)
    _ticket(db, customer)
    admin = login("admin@example.com")
    assert client.get("/api/admin/sync", headers=login("cust@example.com")).status_code == 403

    overview = client.get("/api/admin/sync", headers=admin).json()
    assert overview["counts"]["pending"] == 1 and len(overview["items"]) == 1
    item_id = overview["items"][0]["id"]
    assert client.post(f"/api/admin/sync/{item_id}/retry", headers=admin).status_code == 409

    offline = client.post("/api/admin/sync/run", headers=admin).json()
    assert offline["online"] is False and offline["sent"] == 0
    remote_override["remote"] = mock.remote
    online = client.post("/api/admin/sync/run", headers=admin).json()
    assert online["sent"] == 1
    assert client.get("/api/admin/sync", headers=admin).json()["counts"]["done"] == 1
    ticket = db.scalars(select(SupportTicket)).one()
    db.refresh(ticket)
    assert ticket.sync_state is SyncState.SYNCED


def test_mock_app_module_imports(tmp_path: Path) -> None:
    app = create_mock_app(data_dir=tmp_path)
    assert any(getattr(r, "path", "") == "/helpdesk/tickets" for r in app.routes)
