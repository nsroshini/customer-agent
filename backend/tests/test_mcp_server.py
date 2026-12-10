"""MCP server: same tools, same checks, identity only from the transport."""

import json

import mcp.types as types
import pytest
from mcp import Client
from starlette.testclient import TestClient

from app.mcp_server import build_server, tool_definitions, user_from_email
from app.models.types import RoleName
from app.tools import TOOLS


def _payload(result) -> dict:
    return result.structured_content or json.loads(result.content[0].text)


async def _call(server, name: str, args: dict | None = None) -> types.CallToolResult:
    async with Client(server) as client:
        return await client.call_tool(name, args or {})


def test_lists_exactly_the_allowlisted_tools() -> None:
    defs = {t.name: t for t in tool_definitions()}
    assert set(defs) == set(TOOLS)
    # No tool lets the caller say who they are.
    for tool in defs.values():
        assert "user_id" not in json.dumps(tool.input_schema)
    assert defs["order_status"].annotations.read_only_hint is True
    assert defs["create_support_ticket"].annotations.read_only_hint is False


@pytest.mark.anyio
async def test_stdio_identity_sees_only_own_orders(make_user, make_order) -> None:
    alice = make_user("alice@example.com")
    bob = make_user("bob@example.com")
    make_order(alice, "ORD-10001")
    make_order(bob, "ORD-20002")
    server = build_server(stdio_user=user_from_email("alice@example.com"))

    mine = await _call(server, "order_status", {"order_number": "ORD-10001"})
    assert not mine.is_error
    assert _payload(mine)["order_number"] == "ORD-10001"

    theirs = await _call(server, "order_status", {"order_number": "ORD-20002"})
    assert theirs.is_error
    assert _payload(theirs)["error_code"] == "order_not_found"  # same as a missing order

    orders = _payload(await _call(server, "list_my_orders"))
    assert [o["order_number"] for o in orders["orders"]] == ["ORD-10001"]


@pytest.mark.anyio
async def test_identity_cannot_be_passed_as_an_argument(make_user, make_order) -> None:
    make_user("alice@example.com")
    bob = make_user("bob@example.com")
    make_order(bob, "ORD-20002")
    server = build_server(stdio_user=user_from_email("alice@example.com"))
    result = await _call(server, "list_my_orders", {"user_id": bob.id})
    assert result.is_error
    assert _payload(result)["error_code"] == "invalid_arguments"


@pytest.mark.anyio
async def test_role_checks_still_apply(make_user) -> None:
    make_user("agent@example.com", RoleName.SUPPORT_AGENT)
    server = build_server(stdio_user=user_from_email("agent@example.com"))
    result = await _call(
        server, "create_support_ticket", {"category": "other", "summary": "please help me"}
    )
    assert result.is_error and _payload(result)["error_code"] == "forbidden"


@pytest.mark.anyio
async def test_unknown_tool_and_no_identity_are_refused(make_user) -> None:
    make_user("alice@example.com")
    assert _payload(await _call(build_server(), "list_my_orders"))["error_code"] == (
        "not_authenticated"
    )
    server = build_server(stdio_user=user_from_email("alice@example.com"))
    assert _payload(await _call(server, "run_sql", {"q": "select 1"}))["error_code"] == (
        "unknown_tool"
    )


@pytest.mark.anyio
async def test_inactive_account_is_refused(make_user) -> None:
    make_user("gone@example.com", is_active=False)
    server = build_server(stdio_user=user_from_email("gone@example.com"))
    assert _payload(await _call(server, "list_my_orders"))["error_code"] == "not_authenticated"


@pytest.mark.anyio
async def test_calls_are_audited(make_user, db) -> None:
    from sqlalchemy import select

    from app.models import AuditLog

    make_user("alice@example.com")
    await _call(build_server(stdio_user=user_from_email("alice@example.com")), "list_my_orders")
    db.expire_all()
    actions = db.scalars(select(AuditLog.action)).all()
    assert "tool.list_my_orders" in actions


# ---------------------------------------------------------------- HTTP transport


def _rpc(http: TestClient, method: str, params: dict, token: str | None) -> dict:
    headers = {"accept": "application/json, text/event-stream"}
    if token:
        headers["authorization"] = f"Bearer {token}"
    r = http.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def http() -> TestClient:
    app = build_server().streamable_http_app(
        streamable_http_path="/mcp", stateless_http=True, json_response=True
    )
    with TestClient(app, base_url="http://127.0.0.1:8200") as client:
        yield client


def _tool(http: TestClient, name: str, args: dict, token: str | None) -> dict:
    _rpc(
        http,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
        token,
    )
    return _rpc(http, "tools/call", {"name": name, "arguments": args}, token)["result"]


def test_http_requires_a_valid_token(http, make_user, make_order, client, login) -> None:
    alice = make_user("alice@example.com")
    make_order(alice, "ORD-10001")

    assert _tool(http, "list_my_orders", {}, None)["isError"] is True
    assert _tool(http, "list_my_orders", {}, "not-a-jwt")["isError"] is True

    token = login("alice@example.com")["Authorization"].split()[1]
    ok = _tool(http, "list_my_orders", {}, token)
    assert ok["isError"] is False
    assert ok["structuredContent"]["orders"][0]["order_number"] == "ORD-10001"

    # After logout the same token no longer works for MCP either.
    assert client.post(
        "/api/auth/logout", headers={"Authorization": f"Bearer {token}"}
    ).status_code in (200, 204)
    assert _tool(http, "list_my_orders", {}, token)["isError"] is True
