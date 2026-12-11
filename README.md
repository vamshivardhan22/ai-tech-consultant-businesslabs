# AI Tech Consultant — BusinessLabs Capstone

One shared **Knowledge Brain** (`Python`) powering an **Inbox Agent** (`TypeScript`) and a **Meeting-to-Scope Studio** (`Python`), unified behind a **Next.js** web console (`TypeScript`).

## Architecture
* **`task1-knowledge-brain/` (`Python 3.11+`, FastAPI, SQLite + FTS5):** Polite resumable sitemap crawler, HTML/table/screenshot parser, Claude Vision image understanding, hybrid retrieval (Vector + BM25 + RRF), grounded QA with citations & abstention, daily sitemap sync, and human escalation memory.
* **`task2-inbox-agent/` (`TypeScript` strict mode, Node 24, Express, Zod):** Calls Task 1 over HTTP (`TASK1_API_URL`), classifies 7 email categories, drafts grounded replies, enforces prompt-injection & refund/quote guardrails, records edit diffs for versioned prompt learning, and tracks the auditable **20-consecutive-approval** autonomy rule.
* **`task3-meeting-to-scope/` (`Python 3.11+`, FastAPI):** 5-agent pipeline (`TranscriptAnalyst` → `FeasibilityAgent` via Task 1 API → `ScopeAgent` → `EstimatorAgent` → `ProposalAgent`), overlapping long-transcript chunker, human-approved baseline diff engine, and human approval gate.
* **`web-console/` (`TypeScript`, Next.js):** Non-technical console for Knowledge Chat, Inbox Review & Autonomy Meter, Scope Studio & Diff Viewer, and System Telemetry.

## Prerequisites
* **Python 3.11+** (`fastapi`, `uvicorn`, `httpx`, `anthropic`, `beautifulsoup4`, `pydantic`, `pydantic-settings`, `aiosqlite`, `numpy`, `structlog`, `pytest`)
* **Node.js 22+ / 24+** (`npm`) — or **Docker Desktop**
* **Anthropic API Key** (`ANTHROPIC_API_KEY`)

## One-Command Setup & Run

### Option A — Local Windows / macOS / Linux (Recommended for Dev)
```powershell
copy .env.example .env
# Add your ANTHROPIC_API_KEY inside .env

# Install Node dependencies once:
cd task2-inbox-agent; npm install; cd ..
cd web-console; npm install; cd ..

# Start all 4 services with ONE command:
.\scripts\start.ps1        # Windows PowerShell
# or: ./scripts/start.sh   # macOS / Linux
```

### Option B — Docker Compose (One Command)
```bash
cp .env.example .env
# Add your ANTHROPIC_API_KEY inside .env
docker compose up --build
```

**Endpoints:**
* Unified Web Console: `http://localhost:3000`
* Task 1 Knowledge Brain API + Docs: `http://localhost:8001/docs`
* Task 2 Inbox Agent API: `http://localhost:8002/health`
* Task 3 Meeting-to-Scope API + Docs: `http://localhost:8003/docs`

## Initial Knowledge Ingestion & Evals
```bash
# Polite incremental crawl (run --max-pages 0 for full 1,560-article sitemap)
python task1-knowledge-brain/scripts/run_ingest.py --mode incremental --max-pages 50

# Run unit & integration tests
python -m pytest task1-knowledge-brain/tests -v
cd task2-inbox-agent && npm test && cd ..
python -m pytest task3-meeting-to-scope/tests -v

# Run 60+ end-to-end Claude model & retrieval evals
python evals/run_all_evals.py
```
