# MCP server: the support tools for any agent

`backend/app/mcp_server.py` exposes the assistant's six support tools over the
[Model Context Protocol](https://modelcontextprotocol.io). Any MCP client (Claude Desktop,
Claude Code, or another agent) can look up products and orders, check return and refund
eligibility, and open tickets, with the same rules the built-in assistant follows.

| Tool | Does | Changes data |
|---|---|---|
| `product_lookup` | search active products by name or SKU | no |
| `list_my_orders` | the signed-in customer's orders | no |
| `order_status` | status and delivery estimate of one of their orders | no |
| `check_return_eligibility` | rules-based return decision | no |
| `check_refund_eligibility` | rules-based refund estimate (a person approves refunds) | no |
| `create_support_ticket` | open a ticket (customers only; idempotency key supported) | yes |

Tools are annotated as read-only or not, so clients can ask the person before
`create_support_ticket`.

## Security model

Nothing new is reachable. Every call goes through the same `execute_tool` as the chat
agent. That means an explicit allowlist (an unknown name such as `run_sql` is refused),
Pydantic argument validation that rejects extra fields, role checks, ownership checks on
every order number, fixed safe error messages, and an audit row (`tool.<name>`) per call.

**Who's calling never comes from the arguments.** No tool has a `user_id` parameter, and
passing one is rejected as an invalid argument. Identity comes from the transport:

| Transport | Identity | Use for |
|---|---|---|
| `http` | `Authorization: Bearer <access token>`, the token from `POST /api/auth/login`. It's checked on **every call**: signature, expiry, revocation (logout), active account. The role is re-read from the database. | Remote or shared use. Put it behind HTTPS like the API. |
| `stdio` | The single account named by `MCP_USER_EMAIL` | One person's local client, such as Claude Desktop on a dev machine |

The stdio mode is safe for local use because anyone who can start the process can already
read the SQLite file directly. It refuses to start with `ENVIRONMENT=production`. A customer
using stdio sees only that customer's orders. Another customer's order gives the same
"not found" reply as a missing one.

Tested in `backend/tests/test_mcp_server.py`: own orders only, a `user_id` argument
rejected, staff unable to open customer tickets, unknown tools refused, inactive accounts
refused, every call audited, and the HTTP transport refusing a missing, invalid or
logged-out token. When bound to `127.0.0.1` (the default), the HTTP transport also rejects requests whose
`Host` header doesn't match, which protects against DNS rebinding. In Docker it binds
`0.0.0.0` inside the container, and the compose file publishes it on the host's
`127.0.0.1` only.

Limits: the HTTP transport isn't behind the API's per-IP rate limiter. Put it behind the
same reverse proxy, with a rate limit, before exposing it.

## Running it

From `backend\`, after the normal setup (database migrated and seeded):

```powershell
# Local, as one account (what desktop clients launch)
$env:MCP_USER_EMAIL = "alice@example.com"
.venv\Scripts\python -m app.mcp_server --transport stdio

# HTTP, bearer tokens (http://127.0.0.1:8200/mcp)
.venv\Scripts\python -m app.mcp_server --transport http --port 8200
```

### Claude Code

```powershell
claude mcp add support-tools --env MCP_USER_EMAIL=alice@example.com `
  --env PYTHONPATH=C:\path\to\customer-support-agent\backend `
  -- C:\path\to\customer-support-agent\backend\.venv\Scripts\python.exe -m app.mcp_server
```

### Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "support-tools": {
      "command": "C:\\path\\to\\customer-support-agent\\backend\\.venv\\Scripts\\python.exe",
      "args": ["-m", "app.mcp_server", "--transport", "stdio"],
      "env": {
        "PYTHONPATH": "C:\\path\\to\\customer-support-agent\\backend",
        "MCP_USER_EMAIL": "alice@example.com"
      }
    }
  }
}
```

Then ask, for example: "What's the status of my latest order, and can I return it?"

### HTTP clients

Log in to get a token, then send it with every request:

```powershell
$t = (Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/auth/login `
      -ContentType application/json -Body '{"email":"alice@example.com","password":"..."}').access_token
# MCP client configuration: URL http://127.0.0.1:8200/mcp, header Authorization: Bearer $t
```

Access tokens expire after `ACCESS_TOKEN_MINUTES` (30 by default). The client needs a new
token after that.
