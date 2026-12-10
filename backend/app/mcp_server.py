"""MCP server: the six allowlisted support tools, for any MCP client (Claude Desktop, Claude
Code, other agents).

Every call goes through the same `execute_tool` as the chat agent, so the allowlist, the
Pydantic argument validation (extra fields rejected), the role checks, the ownership checks
on orders and the audit log (`tool.<name>`) all apply unchanged. Nothing new is reachable.

Who the caller is never comes from tool arguments: there is no `user_id` parameter, and an
unknown argument is rejected. Identity comes from the transport:

- **HTTP** (`--transport http`): every tool call must carry `Authorization: Bearer <token>`,
  the same access token the web app gets from POST /api/auth/login. It is checked on every
  call like a REST request: signature, expiry, revocation (logout), and that the account is
  still active. The role is re-read from the database each time.
- **stdio** (`--transport stdio`, what desktop MCP clients launch): the process acts as the
  one account named by MCP_USER_EMAIL. This is a local, single-user setup: whoever can start
  this process can already read the database file directly, so it grants nothing new. It
  refuses to start when ENVIRONMENT=production.

Run:
    cd backend
    .venv\\Scripts\\python -m app.mcp_server --transport stdio        # MCP_USER_EMAIL=...
    .venv\\Scripts\\python -m app.mcp_server --transport http --port 8200
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from collections.abc import Callable
from typing import Any

import anyio
import mcp.types as types
from mcp.server.lowlevel import Server
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import ConfigError, get_settings
from app.db.session import SessionLocal
from app.models import RevokedToken, User
from app.security.tokens import InvalidTokenError, decode_access_token
from app.tools import TOOLS, ToolContext, run_tool

logger = logging.getLogger(__name__)

SERVER_NAME = "customer-support-tools"
INSTRUCTIONS = (
    "Tools of an online store's support system. They always act as the signed-in account: "
    "there is no way to look up another customer's orders. Refund and return results are "
    "rules-based estimates; a person approves any refund. Order numbers look like ORD-10001."
)

# Hints for MCP clients (they decide whether to ask the person before a call).
_ANNOTATIONS = {
    "product_lookup": types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
    "list_my_orders": types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
    "order_status": types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
    "check_return_eligibility": types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
    "check_refund_eligibility": types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
    "create_support_ticket": types.ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
    ),
}

UserResolver = Callable[[Session], User | None]


class NotAuthenticatedError(Exception):
    pass


# ---------------------------------------------------------------- identity


def user_from_token(db: Session, token: str) -> User | None:
    """The same checks as the REST API's get_auth_context."""
    try:
        claims = decode_access_token(token)
    except InvalidTokenError:
        return None
    if db.get(RevokedToken, claims.jti) is not None:
        return None
    user = db.get(User, claims.user_id)
    return user if user is not None and user.is_active else None


def user_from_email(email: str) -> UserResolver:
    def resolve(db: Session) -> User | None:
        user = db.scalars(select(User).where(User.email == email.strip().lower())).first()
        return user if user is not None and user.is_active else None

    return resolve


def bearer_token(request: Any) -> str | None:
    header = request.headers.get("authorization", "") if request is not None else ""
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


# ---------------------------------------------------------------- tools


def tool_definitions() -> list[types.Tool]:
    return [
        types.Tool(
            name=tool.name,
            description=tool.description + " Acts as the signed-in account.",
            # The same Pydantic model execute_tool validates against.
            input_schema=tool.args_model.model_json_schema(),
            annotations=_ANNOTATIONS.get(tool.name),
        )
        for tool in TOOLS.values()
    ]


def _error(message: str, code: str) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=message)],
        structured_content={"ok": False, "error_code": code, "message": message},
        is_error=True,
    )


def call_tool(
    name: str, arguments: dict[str, Any], resolve_user: UserResolver
) -> types.CallToolResult:
    """Synchronous: runs in a worker thread with its own database session."""
    with SessionLocal() as db:
        user = resolve_user(db)
        if user is None:
            return _error("Not authenticated.", "not_authenticated")
        result = run_tool(name, arguments, ToolContext(db=db, user=user))
    if not result.ok:
        return _error(result.message or "The action failed.", result.error_code or "error")
    data = result.data or {}
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
        structured_content=data,
        is_error=False,
    )


def build_server(stdio_user: UserResolver | None = None) -> Server:
    """`stdio_user` is the fixed identity for stdio. HTTP calls ignore it and must carry a
    bearer token; a call with neither is refused."""

    async def on_list_tools(
        _ctx: Any, _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tool_definitions())

    async def on_call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        request = getattr(ctx, "request", None)
        if request is not None:  # HTTP: the token decides, on every call
            token = bearer_token(request)
            if token is None:
                return _error("Not authenticated.", "not_authenticated")

            def resolve(db: Session, token: str = token) -> User | None:
                return user_from_token(db, token)

        elif stdio_user is not None:
            resolve = stdio_user
        else:
            return _error("Not authenticated.", "not_authenticated")
        arguments = dict(params.arguments or {})
        return await anyio.to_thread.run_sync(call_tool, params.name, arguments, resolve)

    return Server(
        SERVER_NAME,
        version="1.0.0",
        instructions=INSTRUCTIONS,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


# ---------------------------------------------------------------- entry point


def _stdio_identity() -> UserResolver:
    settings = get_settings()
    if settings.environment == "production":
        raise ConfigError(
            "The stdio MCP transport acts as a fixed account and is for local use only. "
            "Use --transport http (bearer tokens) in production."
        )
    email = os.environ.get("MCP_USER_EMAIL", "").strip()
    if not email:
        raise ConfigError("Set MCP_USER_EMAIL to the account the stdio MCP server acts as.")
    resolver = user_from_email(email)
    with SessionLocal() as db:
        if resolver(db) is None:
            raise ConfigError("MCP_USER_EMAIL does not match an active account.")
    return resolver


async def _run_stdio(server: Server) -> None:
    from mcp.server.stdio import stdio_server

    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main() -> None:
    ap = argparse.ArgumentParser(description="MCP server for the support tools")
    ap.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8200)
    args = ap.parse_args()
    # stdout is the protocol channel for stdio: logs go to stderr only.
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    if args.transport == "stdio":
        anyio.run(_run_stdio, build_server(stdio_user=_stdio_identity()))
        return

    import uvicorn

    app = build_server().streamable_http_app(
        streamable_http_path="/mcp", stateless_http=True, json_response=True, host=args.host
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
