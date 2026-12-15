# LabFlow AI

**Agentic laboratory booking and document knowledge assistant**

LabFlow AI modernizes the original Streamlit-based laboratory booking MVP into a Next.js/React patient portal and staff workspace while retaining the FastAPI and SQLite data model. The application uses one LangGraph agent with a native RAG tool and MCP operational tools.

## Architecture

```mermaid
flowchart TD
  UI[Next.js patient portal and admin] --> API[FastAPI]
  API --> LG[LangGraph agent + SQLite checkpoints]
  LG --> RAG[Native document retrieval]
  RAG --> CH[Persistent Chroma + Gemini embeddings]
  LG --> MCP[Private MCP server: catalogue and availability]
  API -->|Explicit patient confirmation| MCP
  MCP --> BS[Shared booking service]
  API -->|Admin management| BS
  BS --> DB[(SQLite lab database)]
```

- **AI assistant:** one conversation can use document retrieval and live appointment queries. The agent has no direct write tool; users select a returned window and confirm via the booking form. The API then calls the MCP confirmation tool. This is a deliberate human-in-the-loop design, not autonomous booking.
- **Knowledge base:** admin-only PDF upload (text PDFs, 10 MB/100 pages), 900-character chunks with 150-character overlap, real Gemini embeddings, persistent Chroma, and document/page references. Duplicate files are detected by SHA-256. Delete a document and upload a replacement to reindex. Retrieved sources shown in the UI are retrieval evidence, not a guarantee that every generated claim is supported.
- **Staff workspace:** login, real dashboard totals, appointment creation/rescheduling/cancellation, lab tests, doctors, regular hours, schedules, doctor assignments, lab/test/doctor holidays and knowledge management.
- **Booking service:** transaction-protected capacity checks, lab closures and doctor assignments, server-derived booking times, idempotent patient confirmation and conservative holiday handling (partially closed windows are excluded). The original 75% capacity policy remains, with per-window physical duration limits. Changing a test duration requires regenerating its schedules.

## Quick start (Windows PowerShell or macOS/Linux)

Requirements: Python 3.11 or 3.12 recommended, [uv](https://docs.astral.sh/uv/getting-started/installation/), Node.js 22, npm and a Gemini API key. Internet access is needed to install packages and call Gemini. Run all Python commands from this repository's root so the API and MCP share the same SQLite database.

### 1. Install Python dependencies and configure

```powershell
uv sync
Copy-Item .env.example .env
```

On macOS/Linux use `cp .env.example .env` instead. Edit `.env`: set `GOOGLE_API_KEY`, choose a strong `ADMIN_PASSWORD`, and confirm the configured Gemini chat/embedding models are enabled for your account. Do not commit `.env`.

For a fresh database, optionally create a **synthetic** demo catalogue, practitioner and weekday schedules (no patient data):

```powershell
uv run python scripts/seed_demo.py
```

### 2. Start the private MCP service (terminal 1)

```powershell
uv run python server.py
```

### 3. Start FastAPI (terminal 2)

```powershell
uv run uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

### 4. Start Next.js (terminal 3)

```powershell
cd frontend
npm install
npm run dev
```

Open **http://localhost:3000**. API docs: http://127.0.0.1:8000/docs. The Next.js same-origin rewrite proxies `/backend/*` to FastAPI. For production builds, set `BACKEND_URL` before building if the backend address is different.

### 5. Index the original lab PDF

Click **Staff sign in**, use `ADMIN_USERNAME` and `ADMIN_PASSWORD` from `.env`, then open **Knowledge base**. Review the included original `lab_info.pdf` to ensure it contains approved public-facing information, then upload it. Nothing is indexed automatically. If the catalogue was not seeded, create tests and their schedules before trying appointment booking.

Try a knowledge query supported by the uploaded PDF, then ask “Which tests can I book?” or “Check CBC availability next Monday.” Select an actual slot, enter synthetic patient details, and confirm. The booking should appear in the admin appointment list. No bookings are created by the language model itself.

## Project layout

```
backend/main.py                 API entry point
backend/crud_backend.py         retained lab management endpoints
backend/db_table.py             retained SQLite schema
backend/booking_service.py      shared transactional booking logic
backend/chat_api.py             chat, knowledge and public booking APIs
backend/rag.py                  document indexing and semantic retrieval
langgraph_mcp_backend.py        graph and native RAG tool
server.py                       private FastMCP operations
utils/schedule_win.py           capacity and window generation
frontend/app/                   responsive Next.js application
scripts/seed_demo.py            optional synthetic demo setup
tests/                          offline backend regression tests
legacy_streamlit/               original UI and experimental code archive
```

## Tests and verification

```powershell
uv run pytest -q
cd frontend
npm run typecheck
npm run build
```

During this revision, the offline FastAPI/SQLite regression tests passed and the TypeScript files passed a syntax-transpilation check. A full frontend build, browser walkthrough, and real Gemini, Chroma and MCP integration run were not possible in the editing environment because package registry access and API credentials were unavailable. Dependency lockfiles must be generated locally (`uv sync`, `npm install`); the original lockfile is archived. The new graph/MCP and RAG integration must be smoke-tested with real credentials before showcasing or deploying.

## MVP scope and security limitations

This is a local single-lab portfolio MVP, not a certified production healthcare system. Use synthetic data. MCP and FastAPI must stay on loopback/private network; do not expose the MCP write tool to arbitrary clients. Admin sessions are in memory and expire after eight hours; conversation ownership is scoped to a browser session cookie, not a registered patient account. Admin passwords are configured via environment, not through the legacy password reset endpoint. HTTPS, persistent staff identities and RBAC, public endpoint abuse prevention/rate limits, CSRF protection beyond SameSite cookies, audit trails, backups, data retention, encryption, observability, privacy/compliance review, and additional integration tests are needed before deployment for actual patients. The app is not a diagnostic tool. Do not upload patient records. Scanned PDFs need OCR first. RAG threshold and embedding model must be evaluated against the actual lab documents. Switching embedding models creates a separate Chroma collection and requires reindexing.

The Streamlit source in `legacy_streamlit/` is archival and not a supported fallback runtime. The frontend uses Tailwind with custom reusable React components rather than adding a large UI-component library. Chat streams completed graph steps (NDJSON), not individual model tokens.
