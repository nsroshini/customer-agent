# One image for the API and the web app (FastAPI serves frontend/dist on the same origin).
# Also used for the MCP server and the mock remote services, with a different command.
#
#   docker build -t support-agent .
#   docker compose up            (see docker-compose.yml and docs/DEPLOYMENT.md)

# ---------- 1. web app ----------
FROM node:22-alpine AS web
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- 2. Python dependencies ----------
FROM python:3.11-slim AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

# ---------- 3. runtime ----------
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    SERVE_FRONTEND=true \
    SYNC_WORKER_ENABLED=true

# Layout mirrors the repository, so the app's repo-relative defaults (data/, frontend/dist)
# resolve without extra settings: config.py's REPO_ROOT is /app.
WORKDIR /app
RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin app
COPY --from=deps /opt/venv /opt/venv
COPY backend/ /app/backend/
COPY data/sample_documents/ /app/data/sample_documents/
COPY data/sample_orders/ /app/data/sample_orders/
COPY data/sample_products/ /app/data/sample_products/
COPY --from=web /src/frontend/dist/ /app/frontend/dist/
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh

# The embedding model (87 MB) is baked into the image, so containers start offline.
# The dummy key exists only for this build step (settings validation); it is not in the image.
RUN cd /app/backend \
    && JWT_SECRET_KEY=build-only-dummy-key-not-used-at-runtime-000 \
       python -m app.rag.embeddings --download \
    && chmod +x /usr/local/bin/entrypoint.sh \
    && mkdir -p /app/data/kb_uploads /app/data/chroma /app/data/mock_remote \
    && chown -R app:app /app/data

USER app
WORKDIR /app/backend
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"
ENTRYPOINT ["entrypoint.sh"]
CMD ["api"]
