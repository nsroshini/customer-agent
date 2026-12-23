#!/bin/sh
# Container entrypoint. First argument picks the process:
#   api          migrate the database, index the knowledge base, serve API + web app (default)
#   mcp-http     MCP server for the support tools, bearer-token auth (docs/MCP.md)
#   mock-remote  the mock carrier/helpdesk services (development and demos only)
#   anything else is run as a command, e.g. `python -m app.db.seed --reset`
set -eu
cd /app/backend

case "${1:-api}" in
  api)
    alembic upgrade head

    # Demo data. Off unless SEED_DEMO_DATA=true. The demo accounts share SEED_DEMO_PASSWORD,
    # so this is only for a demo instance with synthetic data, never for real customers.
    # The seed script refuses ENVIRONMENT=production; for a public demo that otherwise runs
    # with production settings, this explicit flag is the one way past that guard.
    if [ "${SEED_DEMO_DATA:-false}" = "true" ]; then
      echo "WARNING: SEED_DEMO_DATA=true: loading synthetic demo accounts (shared password)." >&2
      ENVIRONMENT=development python -m app.db.seed || true   # exits 1 when already seeded
    fi

    # Index data/sample_documents. Unchanged files are skipped (hash check), so this is cheap
    # on every start. An empty vector store with a populated database (e.g. a new Chroma
    # volume) is rebuilt from scratch. If Chroma cannot be reached, start without indexing:
    # orders, refunds, tickets and escalation work without it, policy questions are answered
    # "knowledge base unavailable" until it is back, and the next start indexes.
    kb_state="$(python - <<'PY'
from app.db.session import SessionLocal
from app.models import KBDocument
from app.rag.store import VectorStoreUnavailableError, get_store
from sqlalchemy import select

with SessionLocal() as db:
    try:
        empty = get_store().count() == 0
    except VectorStoreUnavailableError:
        print("unreachable", end="")
    else:
        stale = empty and db.scalar(select(KBDocument.id).limit(1)) is not None
        print("reset" if stale else "ok", end="")
PY
)"
    case "$kb_state" in
      reset) python -m app.rag.ingest --reset ;;
      unreachable) echo "WARNING: vector store unreachable: starting without indexing." >&2 ;;
      *) python -m app.rag.ingest ;;
    esac

    exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers
    ;;
  mcp-http)
    exec python -m app.mcp_server --transport http --host 0.0.0.0 --port "${MCP_PORT:-8200}"
    ;;
  mock-remote)
    exec uvicorn mock_remote.app:app --host 0.0.0.0 --port "${MOCK_REMOTE_PORT:-8100}"
    ;;
  *)
    exec "$@"
    ;;
esac
