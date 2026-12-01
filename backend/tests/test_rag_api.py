import pytest

from app.api.kb import get_kb_store
from app.llm import get_llm
from app.main import app
from app.models.types import RoleName
from app.rag.chunking import Chunk
from tests.fakes import FakeLLM, make_store


@pytest.fixture
def kb_overrides():
    store = make_store()
    store.add_document_chunks(
        doc_id=1,
        source="returns.md",
        title="Returns Policy",
        category="policy",
        chunks=[
            Chunk(0, "Gift cards", "Returns Policy > Gift cards\nGift cards are non-refundable.")
        ],
    )
    llm = FakeLLM({"found": True, "citations": [1], "answer": "Gift cards are non-refundable."})
    app.dependency_overrides[get_kb_store] = lambda: store
    app.dependency_overrides[get_llm] = lambda: llm
    yield
    app.dependency_overrides.clear()


def test_ask_requires_login(client) -> None:
    assert client.post("/api/kb/ask", json={"question": "gift cards?"}).status_code == 401


def test_ask_returns_answer_with_sources(client, make_user, login, kb_overrides) -> None:
    make_user("alice@example.com")
    r = client.post(
        "/api/kb/ask",
        json={"question": "are gift cards refundable"},
        headers=login("alice@example.com"),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "generated"
    assert body["sources"] == [
        {
            "title": "Returns Policy",
            "source": "returns.md",
            "section": "Gift cards",
            "score": body["sources"][0]["score"],
        }
    ]


@pytest.mark.parametrize(
    "payload", [{"question": ""}, {"question": "x" * 1001}, {"question": "hi", "role": "admin"}]
)
def test_ask_validates_input(client, make_user, login, kb_overrides, payload) -> None:
    make_user("alice@example.com")
    r = client.post("/api/kb/ask", json=payload, headers=login("alice@example.com"))
    assert r.status_code == 422


@pytest.mark.parametrize(("role", "expected"), [(RoleName.CUSTOMER, 403), (RoleName.ADMIN, 200)])
def test_kb_document_list_is_admin_only(client, make_user, login, role, expected) -> None:
    make_user("u@example.com", role)
    assert (
        client.get("/api/admin/kb/documents", headers=login("u@example.com")).status_code
        == expected
    )
