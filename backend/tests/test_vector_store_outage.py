"""A Chroma server (CHROMA_HOST, Docker Compose) that cannot be reached.

The server is simulated at the transport boundary: FlakyServer wraps a real in-memory Chroma
client and raises httpx.ConnectError, as chromadb's HTTP client does, while it is "down"
(chromadb.HttpClient itself raises a ValueError from that error when it cannot connect). One test
uses the real chromadb.HttpClient against a closed local port.
"""

import socket
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import chromadb
import httpx
import pytest
from sqlalchemy import select

from app.agent.graph import SupportAgent
from app.agent.intents import IntentClassifier
from app.api import health
from app.api import kb as kb_api
from app.api.chat import get_agent
from app.api.health import knowledge_base_status
from app.api.kb import get_kb_store
from app.core.config import get_settings
from app.llm import get_llm
from app.main import app
from app.models import KBDocument, Order, OrderItem, Product, SupportTicket
from app.models.types import KBDocumentStatus, OrderStatus, RoleName
from app.rag import store as store_module
from app.rag.chunking import Chunk
from app.rag.store import KnowledgeStore, VectorStoreUnavailableError, chroma_settings
from app.services.chat import handle_message
from tests.fakes import FakeEmbedder, FakeLLM

UNAVAILABLE_REPLY = "can't reach our help documents"
REFUND_TEXT = (
    "Returns Policy > Refund timing\n"
    "Refunds are issued to the original payment method within 5 to 7 business days."
)


class _Collection:
    """Forwards to a real collection, or fails like a lost connection while the server is down."""

    def __init__(self, server: "FlakyServer", real: Any) -> None:
        self._server, self._real = server, real

    def __getattr__(self, name: str) -> Any:
        method = getattr(self._real, name)

        def call(*args: Any, **kwargs: Any) -> Any:
            if self._server.down:
                raise httpx.ConnectError("[Errno 111] Connection refused")
            if self._server.broken:
                raise RuntimeError("a programming error, not an outage")
            return method(*args, **kwargs)

        return call


class _Client:
    def __init__(self, server: "FlakyServer") -> None:
        self._server = server

    def get_or_create_collection(self, **kwargs: Any) -> _Collection:
        if self._server.down:
            raise httpx.ConnectError("[Errno 111] Connection refused")
        return _Collection(self._server, self._server.real.get_or_create_collection(**kwargs))

    def delete_collection(self, name: str) -> None:
        if self._server.down:
            raise httpx.ConnectError("[Errno 111] Connection refused")
        self._server.real.delete_collection(name)


class FlakyServer:
    """A Chroma "server" whose data survives outages (as with the compose volume)."""

    def __init__(self) -> None:
        self.real = chromadb.EphemeralClient(settings=chroma_settings())
        self.down = False
        self.broken = False
        self.connects = 0

    def connect(self) -> Any:
        self.connects += 1
        if self.down:
            # What chromadb.HttpClient raises when the server refuses the connection.
            try:
                raise httpx.ConnectError("[Errno 111] Connection refused")
            except httpx.ConnectError:
                raise ValueError(
                    "Could not connect to a Chroma server. Are you sure it is running?"
                ) from None
        return _Client(self)

    def store(self) -> KnowledgeStore:
        return KnowledgeStore(
            None, FakeEmbedder(), f"test_{uuid.uuid4().hex[:8]}", connect=self.connect
        )


def _index(store: KnowledgeStore) -> None:
    store.add_document_chunks(
        doc_id=1,
        source="returns.md",
        title="Returns Policy",
        category="policy",
        chunks=[Chunk(0, "Refund timing", REFUND_TEXT)],
    )


@pytest.fixture
def no_wait(monkeypatch):
    """Reconnect on the next call instead of after RECONNECT_AFTER_SECONDS."""
    monkeypatch.setattr(store_module, "RECONNECT_AFTER_SECONDS", 0.0)


# ---------- the store ----------


def test_server_down_at_startup_is_not_touched_until_needed():
    server = FlakyServer()
    server.down = True
    store = server.store()  # what get_store() builds: no connection yet
    assert server.connects == 0
    with pytest.raises(VectorStoreUnavailableError):
        store.count()
    with pytest.raises(VectorStoreUnavailableError):
        store.query("refund timing", 4)  # an outage, never an empty result
    # Within RECONNECT_AFTER_SECONDS a call fails at once instead of waiting on the server.
    assert server.connects == 1


def test_store_recovers_when_the_server_comes_back(no_wait):
    server = FlakyServer()
    server.down = True
    store = server.store()
    with pytest.raises(VectorStoreUnavailableError):
        store.count()
    server.down = False
    _index(store)
    assert store.count() == 1
    assert store.query("how long do refunds take", 4)[0].title == "Returns Policy"


def test_connection_lost_mid_session_then_recovered(no_wait):
    server = FlakyServer()
    store = server.store()
    _index(store)
    assert store.query("refund timing", 4)
    server.down = True
    with pytest.raises(VectorStoreUnavailableError):
        store.query("refund timing", 4)
    with pytest.raises(VectorStoreUnavailableError):
        store.lexical_search("refund timing", 4)
    server.down = False
    # Reopened by name: the indexed data (kept by the server) is served again.
    assert store.query("refund timing", 4)[0].doc_id == 1
    assert server.connects == 1  # the client is reused; only the collection is reopened


def test_reconnect_waits_for_the_interval():
    server = FlakyServer()
    store = server.store()
    _index(store)
    server.down = True
    with pytest.raises(VectorStoreUnavailableError):
        store.count()
    server.down = False
    # Still inside RECONNECT_AFTER_SECONDS (10 s): no new attempt yet.
    with pytest.raises(VectorStoreUnavailableError):
        store.count()


def test_other_errors_are_not_reported_as_an_outage():
    server = FlakyServer()
    store = server.store()
    _index(store)
    server.broken = True
    with pytest.raises(RuntimeError, match="programming error"):
        store.count()


def test_real_http_client_against_a_closed_port_is_an_outage():
    """The real chromadb.HttpClient error chain is recognised (port reserved, then closed)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    def connect() -> Any:
        return chromadb.HttpClient(host="127.0.0.1", port=port, settings=chroma_settings())

    store = KnowledgeStore(None, FakeEmbedder(), "unreachable", connect=connect)
    with pytest.raises(VectorStoreUnavailableError):
        store.count()


def test_get_store_with_a_server_does_not_connect_at_startup(monkeypatch):
    attempts: list[str] = []

    def http_client(**kwargs: Any) -> Any:
        attempts.append(kwargs["host"])
        raise AssertionError("connected before the store was used")

    settings = get_settings().model_copy(update={"chroma_host": "chroma.invalid"})
    monkeypatch.setattr(store_module, "get_settings", lambda: settings)
    monkeypatch.setattr(store_module, "get_embedder", FakeEmbedder)
    monkeypatch.setattr(store_module.chromadb, "HttpClient", http_client)
    store_module.get_store.cache_clear()
    try:
        store = store_module.get_store()
        assert attempts == []  # building the store (and the agent) needs no server
        assert store.embedder is not None
    finally:
        store_module.get_store.cache_clear()


def test_embedded_store_is_unchanged():
    client = chromadb.EphemeralClient(settings=chroma_settings())
    store = KnowledgeStore(client, FakeEmbedder(), f"test_{uuid.uuid4().hex[:8]}")
    assert store._handle is not None  # opened when created, as before
    _index(store)
    assert store.count() == 1 and store.query("refund timing", 4)[0].doc_id == 1
    store.reset()
    assert store.count() == 0
    with pytest.raises(ValueError):
        KnowledgeStore(None, FakeEmbedder(), "no-client")


# ---------- the agent and the API during an outage ----------


@pytest.fixture
def shop(db, make_user):
    alice, bob = make_user("alice@example.com"), make_user("bob@example.com")
    product = Product(
        sku="ELEC-1001",
        name="Aurora Wireless Earbuds",
        category="electronics",
        price_cents=599900,
        stock_qty=5,
        warranty_months=12,
    )
    db.add(product)
    db.flush()
    now = datetime.now(UTC)
    for number, owner in (("ORD-10001", alice), ("ORD-20001", bob)):
        db.add(
            Order(
                order_number=number,
                user_id=owner.id,
                status=OrderStatus.DELIVERED,
                placed_at=now - timedelta(days=20),
                shipped_at=now - timedelta(days=10),
                delivered_at=now - timedelta(days=7),
                total_cents=599900,
                ship_city="Chennai",
                ship_country="IN",
                items=[OrderItem(product_id=product.id, quantity=1, unit_price_cents=599900)],
            )
        )
    db.commit()
    return {"alice": alice, "bob": bob}


@pytest.fixture
def outage():
    """An agent and KB endpoints whose Chroma server is down."""
    server = FlakyServer()
    store = server.store()
    _index(store)
    server.down = True
    answer = "5 to 7 business days"
    llm = FakeLLM({"intent": "unclear", "found": True, "citations": [1], "answer": answer})
    agent = SupportAgent(llm=llm, store=store, classifier=IntentClassifier(None, llm))
    app.dependency_overrides[get_agent] = lambda: agent
    app.dependency_overrides[get_kb_store] = lambda: store
    app.dependency_overrides[get_llm] = lambda: llm
    yield server, store, agent
    for dependency in (get_agent, get_kb_store, get_llm):
        app.dependency_overrides.pop(dependency, None)


def test_policy_question_says_unavailable_and_escalation_still_works(db, shop, outage):
    _server, _store, agent = outage
    a = handle_message(db, shop["alice"], agent, "How long do refunds take?", None)
    assert UNAVAILABLE_REPLY in a.reply and a.sources == []
    assert "5 to 7" not in a.reply  # nothing is made up while the documents are unreachable
    b = handle_message(db, shop["alice"], agent, "yes", a.conversation_id)
    assert b.ticket and b.ticket["created"]
    assert db.scalars(select(SupportTicket)).one().category == "human_request"


def test_orders_returns_and_refunds_work_without_the_vector_store(db, shop, outage):
    _server, _store, agent = outage
    order = handle_message(db, shop["alice"], agent, "Where is my order ORD-10001?", None)
    assert "ORD-10001 is delivered" in order.reply
    ret = handle_message(db, shop["alice"], agent, "I'd like to return my order ORD-10001", None)
    assert "can be returned" in ret.reply and ret.tools == ["check_return_eligibility"]
    refund = handle_message(
        db, shop["alice"], agent, "I changed my mind, refund my order ORD-10001", None
    )
    assert "INR 5,849.00" in refund.reply and "can't approve refunds" in refund.reply
    yes = handle_message(db, shop["alice"], agent, "yes", refund.conversation_id)
    assert yes.ticket["created"]


def test_authorization_is_enforced_during_an_outage(client, db, shop, login, make_user, outage):
    assert client.post("/api/chat", json={"message": "where is ORD-10001"}).status_code == 401
    make_user("agent@example.com", RoleName.SUPPORT_AGENT)
    staff = login("agent@example.com")
    assert client.post("/api/chat", json={"message": "hi"}, headers=staff).status_code == 403
    r = client.post(
        "/api/chat",
        json={"message": "where is my order ORD-20001"},
        headers=login("alice@example.com"),
    )
    assert r.status_code == 200
    assert "couldn't find order ORD-20001" in r.json()["reply"]  # bob's order stays hidden


def test_chat_over_http_is_200_not_500(client, shop, login, outage):
    h = login("alice@example.com")
    policy = client.post("/api/chat", json={"message": "How long do refunds take?"}, headers=h)
    assert policy.status_code == 200 and UNAVAILABLE_REPLY in policy.json()["reply"]
    order = client.post("/api/chat", json={"message": "where is ORD-10001"}, headers=h)
    assert order.status_code == 200 and "ORD-10001 is delivered" in order.json()["reply"]


def test_kb_endpoints_answer_503_without_details(
    client, db, shop, login, make_user, outage, tmp_path, monkeypatch
):
    settings = get_settings().model_copy(update={"kb_upload_dir": tmp_path})
    monkeypatch.setattr(kb_api, "get_settings", lambda: settings)
    ask = client.post(
        "/api/kb/ask", json={"question": "refund timing?"}, headers=login("alice@example.com")
    )
    assert ask.status_code == 503
    assert ask.json() == {"detail": "Knowledge base unavailable"}

    make_user("admin@example.com", RoleName.ADMIN)
    admin = login("admin@example.com")
    upload = client.post(
        "/api/admin/kb/documents",
        headers=admin,
        files={"file": ("hours.md", b"# Hours\n\n## Opening\nOpen 9 to 6.\n", "text/markdown")},
    )
    assert upload.status_code == 503 and upload.json() == {"detail": "Knowledge base unavailable"}
    assert db.scalars(select(KBDocument)).all() == []  # nothing half-indexed is recorded
    assert not (tmp_path / "hours.md").exists() and not any((tmp_path / ".incoming").iterdir())

    doc = KBDocument(
        filename="kept.md",
        title="Kept",
        category="policy",
        sha256="0" * 64,
        status=KBDocumentStatus.INDEXED,
        chunk_count=1,
    )
    db.add(doc)
    db.commit()
    gone = client.delete(f"/api/admin/kb/documents/{doc.id}", headers=admin)
    assert gone.status_code == 503
    db.expire_all()
    assert db.get(KBDocument, doc.id) is not None  # not deleted from the database either
    # Customers stay limited to their own role during the outage.
    customer = client.delete(
        f"/api/admin/kb/documents/{doc.id}", headers=login("alice@example.com")
    )
    assert customer.status_code == 403
    for response in (ask, upload, gone):
        assert "chroma" not in response.text.lower() and "connect" not in response.text.lower()


def test_policy_answers_return_after_recovery(db, shop, outage, no_wait):
    server, _store, agent = outage
    question = "How long do refunds to the original payment method take?"
    down = handle_message(db, shop["alice"], agent, question, None)
    assert UNAVAILABLE_REPLY in down.reply
    server.down = False
    up = handle_message(db, shop["alice"], agent, question, None)
    assert up.sources and up.sources[0]["title"] == "Returns Policy"
    assert UNAVAILABLE_REPLY not in up.reply


def test_readiness_is_degraded_not_down_then_recovers(client, monkeypatch, no_wait):
    server = FlakyServer()
    store = server.store()
    monkeypatch.setattr(health, "get_store", lambda: store)
    app.dependency_overrides.pop(knowledge_base_status, None)  # the real check
    server.down = True
    r = client.get("/api/health/ready")
    assert r.status_code == 200  # the app still serves orders, refunds and tickets
    assert r.json() == {"status": "degraded", "database": "ok", "knowledge_base": "unavailable"}
    server.down = False
    r = client.get("/api/health/ready")
    assert r.json() == {"status": "ok", "database": "ok", "knowledge_base": "ok"}
    assert client.get("/api/health").json() == {"status": "ok"}  # Docker's liveness check
