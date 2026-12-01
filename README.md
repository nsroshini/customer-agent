# Offline-First Agentic AI Customer Support System

A local customer support assistant for an online store, built for a mid-range laptop:
FastAPI + SQLite backend, React frontend, and (in later phases) a local Qwen3 model via Ollama, RAG over ChromaDB, and a LangGraph agent.

> **Project status:** Phase 4 of 11 complete: database, authentication, role-based access, a local LLM layer (Qwen3 1.7B on Ollama, GPU-verified) and offline RAG over the policy documents with citations (`POST /api/kb/ask`). No chat agent or UI yet.
> See [PROJECT_STATUS.md](PROJECT_STATUS.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Requirements
- Windows 10/11 (tested), Python 3.11, Node.js ≥ 22.12 (tested on 26.14 LTS)

## Setup
```powershell
# Backend (from the repo root)
python -m venv backend\.venv
backend\.venv\Scripts\python -m pip install -r backend\requirements-dev.txt
copy .env.example .env      # then fill in JWT_SECRET_KEY and SEED_DEMO_PASSWORD

# Database: create tables, then load synthetic demo data
cd backend
.venv\Scripts\alembic upgrade head
.venv\Scripts\python -m app.db.seed          # add --reset to wipe and reseed
cd ..

# Frontend
cd frontend
npm install
```

## Local model (one-time)
```powershell
winget install --id Ollama.Ollama --exact
powershell -ExecutionPolicy Bypass -File scripts\start_ollama.ps1
ollama pull qwen3:1.7b
# optional benchmark (GPU vs CPU):
backend\.venv\Scripts\python scripts\benchmark_llm.py
```

## Knowledge base (one-time setup, then works offline)
```powershell
cd backend
.venv\Scripts\python -m app.rag.embeddings --download   # 87 MB ONNX model into data\models (needs internet once)
.venv\Scripts\python -m app.rag.ingest                  # index data\sample_documents (add --reset to rebuild)
cd ..
backend\.venv\Scripts\python scripts\benchmark_rag.py   # optional: quality, speed and memory report
```

## Run (two terminals)
```powershell
# Terminal 1: API on http://127.0.0.1:8000 (docs at /docs)
cd backend
.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000

# Terminal 2: UI on http://localhost:5173
cd frontend
npm run dev
```

## Demo accounts (synthetic)
`alice@`, `bob@`, `carol@example.com` (customers), `agent@example.com` (support agent), `admin@example.com` (admin).
All use the `SEED_DEMO_PASSWORD` from your `.env`.

## Test
```powershell
cd backend
.venv\Scripts\python -m pytest -q
.venv\Scripts\ruff check .
cd ..\frontend
npm run build
npm run lint
```
