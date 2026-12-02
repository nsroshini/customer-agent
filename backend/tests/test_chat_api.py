"""HTTP layer for chat: auth, RBAC, validation, conversation ownership."""

import pytest

from app.agent.graph import SupportAgent
from app.agent.intents import IntentClassifier
from app.api.chat import get_agent
from app.main import app
from app.models.types import RoleName
from tests.fakes import FakeLLM


@pytest.fixture(autouse=True)
def fake_agent():
    llm = FakeLLM({"intent": "unclear"})
    app.dependency_overrides[get_agent] = lambda: SupportAgent(
        llm=llm, store=None, classifier=IntentClassifier(None, llm)
    )
    yield
    app.dependency_overrides.clear()


def test_chat_requires_login(client):
    assert client.post("/api/chat", json={"message": "hi"}).status_code == 401


def test_staff_cannot_use_customer_chat(client, make_user, login):
    make_user("agent@example.com", RoleName.SUPPORT_AGENT)
    r = client.post("/api/chat", json={"message": "hi"}, headers=login("agent@example.com"))
    assert r.status_code == 403


@pytest.mark.parametrize(
    "body",
    [
        {"message": ""},
        {"message": "x" * 2001},
        {"message": "hi", "user_id": 2},
        {"message": "hi", "conversation_id": 0},
    ],
)
def test_chat_validation(client, make_user, login, body):
    make_user("alice@example.com")
    assert (
        client.post("/api/chat", json=body, headers=login("alice@example.com")).status_code == 422
    )


def test_chat_and_history(client, make_user, login):
    make_user("alice@example.com")
    h = login("alice@example.com")
    r = client.post("/api/chat", json={"message": "hello"}, headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["intent"] == "greeting" and body["ticket"] is None
    conv = body["conversation_id"]

    r2 = client.post("/api/chat", json={"message": "thanks", "conversation_id": conv}, headers=h)
    assert r2.json()["conversation_id"] == conv

    convs = client.get("/api/conversations", headers=h).json()
    assert [c["id"] for c in convs] == [conv] and convs[0]["title"] == "hello"
    msgs = client.get(f"/api/conversations/{conv}/messages", headers=h).json()
    assert [m["sender"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert "tools_json" not in msgs[1] and "intent" not in msgs[1]


def test_other_users_conversation_is_404(client, make_user, login):
    make_user("alice@example.com")
    make_user("bob@example.com")
    conv = client.post(
        "/api/chat", json={"message": "hello"}, headers=login("alice@example.com")
    ).json()["conversation_id"]
    bob = login("bob@example.com")
    assert client.get(f"/api/conversations/{conv}/messages", headers=bob).status_code == 404
    r = client.post("/api/chat", json={"message": "hi", "conversation_id": conv}, headers=bob)
    assert r.status_code == 404
    assert client.get("/api/conversations", headers=bob).json() == []
