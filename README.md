# TaskFlow Support Agent

**Minimal agent, maximum reliability.**

A production-grade conversational AI support agent for TaskFlow (a fictional project management SaaS). Built with Python 3.12 and FastAPI, it combines tool-augmented generation, session memory, full-text knowledge base search, and structured ticket management — all optimized for reliability over complexity.

**One command to run the full stack:** `docker compose up`

## Architecture

```mermaid
graph TB
    Client["Client (curl / Demo UI)"]
    App["FastAPI App :8000"]

    subgraph Agent["Agent Loop (max 5 tool calls/turn)"]
        LLM["Claude 3.7 Sonnet (via MeshAPI)"]
        Dispatch["Tool Dispatcher"]
    end

    subgraph Tools
        KB["search_knowledge_base"]
        Ticket["manage_ticket"]
    end

    subgraph Storage
        SQLite["SQLite + FTS5"]
        Sessions["Session JSON Files"]
    end

    subgraph Reliability
        Retry["Exponential Backoff (tenacity)"]
        Guard["Tool Error → Structured JSON"]
        Truncate["Conversation Truncation"]
    end

    Client --> App
    App --> Agent
    LLM --> Dispatch
    Dispatch --> KB
    Dispatch --> Ticket
    KB --> SQLite
    Ticket --> SQLite
    Agent --> Sessions
    LLM --> Retry
    Dispatch --> Guard
    Sessions --> Truncate
```

### Stack

| Component | Technology | Purpose |
|-----------|-----------|---------|
| API server | FastAPI (async) | REST endpoints + demo UI |
| LLM | Claude 3.7 Sonnet via MeshAPI | Tool-augmented generation |
| Knowledge base | SQLite FTS5 | Full-text search over 25 help articles |
| Ticket system | SQLite | CRUD with duplicate detection |
| Session memory | JSON files | Conversation buffer + slot store |
| Retry logic | tenacity | Exponential backoff on transient LLM errors |
| Observability | structlog | JSON-structured logs with request correlation |
| Config | pydantic-settings | Env-var driven, validated at startup |
| Containerization | Docker (multi-stage) | Non-root user, named volumes, healthcheck |

### Design Decisions

| Decision | Rationale |
|----------|-----------|
| Plain OpenAI SDK (no LangChain/LangGraph) | Minimal dependency surface, full control over the tool loop, easier to debug |
| FTS5 with LIKE fallback | Zero-infra search — no embedding model or vector DB needed; fallback handles syntax edge cases |
| Session memory as JSON files | No Redis/external store; survives restarts via Docker volumes; trivially inspectable |
| Tools never raise exceptions | All errors returned as structured JSON — LLM self-corrects instead of crashing |
| Max 5 tool calls per turn | Hard loop guard prevents runaway agent behavior |
| Standalone FTS5 table | Avoids content-sync triggers; simpler schema at the cost of manual dual-insert during seeding |
| DB module decoupled from config | Seed script works without LLM credentials set |
| Conversation truncation preserves system prompt | Ensures agent behavior stays consistent even in long sessions |

## Prerequisites

- Docker + Docker Compose
- API key: [MeshAPI](https://meshapi.ai) — a unified LLM proxy that provides access to Claude, GPT-4o, and other models via the standard OpenAI SDK interface. Sign up at [meshapi.ai](https://meshapi.ai) to get a key.

## Quickstart

```bash
# 1. Clone and configure
git clone https://github.com/livestrong-net/taskflow-support-agent.git
cd taskflow-support-agent
cp .env.example .env
# Edit .env — set MESH_API_KEY
# (Optional) If Anthropic upstream is unavailable, switch model:
#   LLM_MODEL=openai/gpt-4o

# 2. Start the stack
docker compose up

# 3. Verify health
curl http://localhost:8000/health

# 4. Open the demo UI
open http://localhost:8000/demo
```

## Demo UI

A lightweight chat interface served at:

```
http://localhost:8000/demo
```

- Ask questions about TaskFlow features, billing, integrations, or troubleshooting
- Request ticket creation, lookup, or updates
- See which tools the agent used for each response
- Session continuity — conversation persists across messages via `session_id`

## Docker Commands

### Running the Stack

```bash
# Start in background
docker compose up -d

# Stop gracefully
docker compose down

# Stop and wipe all data (DB + sessions)
docker compose down -v

# Rebuild after code changes
docker compose up -d --build
```

### Checking Logs

```bash
# Live tail
docker compose logs -f

# Last 50 lines
docker compose logs --tail 50
```

### Running Locally (without Docker)

```bash
# Install dependencies
python3 -m venv .venv && source .venv/bin/activate
pip install fastapi "uvicorn[standard]" openai pydantic pydantic-settings structlog tenacity python-dotenv

# Seed the database
PYTHONPATH=src python3 scripts/seed_db.py

# Start the server
PYTHONPATH=src uvicorn app.main:app --port 8000 --reload
```

## API Reference

Interactive docs at `http://localhost:8000/docs` (Swagger UI).

### `GET /health`

Health check.

```bash
curl http://localhost:8000/health
```

```json
{"status": "ok"}
```

### `POST /chat`

Send a message to the support agent.

```bash
curl -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{
    "message": "How much does the Pro plan cost?",
    "session_id": null
  }'
```

Response:

```json
{
  "response": "The TaskFlow Pro plan costs $29 per month per workspace...",
  "session_id": "sess_acb9e9e8",
  "tool_calls_made": ["search_knowledge_base"]
}
```

**Parameters:**
- `message` (string, required) — the user's message
- `session_id` (string, optional) — pass a previous `session_id` to continue a conversation; omit for a new session

### `GET /session/{session_id}`

Inspect session state.

```bash
curl http://localhost:8000/session/sess_acb9e9e8
```

```json
{
  "session_id": "sess_acb9e9e8",
  "slots": {},
  "message_count": 5,
  "created_at": "2026-05-09T13:22:52+00:00",
  "last_active": "2026-05-09T13:23:01+00:00"
}
```

## Tools

### `search_knowledge_base`

Searches the 25-article help center via SQLite FTS5. Returns top 3 matches ranked by relevance.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `query` | string | Yes | Search query (multi-word, OR-joined) |

The agent always calls this before creating tickets — per the system prompt's 4-case decision logic.

**Reliability:** FTS5 special characters are sanitized. On syntax errors, falls back to `LIKE`-based search.

### `manage_ticket`

Full CRUD for support tickets.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `action` | enum | Yes | `create`, `get`, `update`, `list` |
| `ticket_id` | string | For get/update | Ticket ID (e.g., `TKT-3B4C03`) |
| `user_id` | string | For create | Customer ID (e.g., `cust_003`) |
| `issue_summary` | string | For create | Description of the issue |
| `priority` | enum | No | `low`, `medium` (default), `high` |
| `note` | string | For update | Note to append to the ticket |

**Reliability:** Duplicate detection — same user + same summary within 1 hour returns existing ticket instead of creating a duplicate.

## Agent Behavior

The agent follows a 4-case decision tree encoded in the system prompt:

1. **KB answers the question** → Respond with the answer, cite the source article
2. **KB answers but customer is still stuck** → Acknowledge, create a ticket, return the ticket ID
3. **Customer asks about an existing ticket** → Look it up via `manage_ticket(action="get")`
4. **KB has no answer** → Say so honestly, create a ticket, return the ticket ID

**Hard rules:**
- Always search KB before creating tickets
- Never fabricate information not in KB results
- Always confirm ticket IDs back to the user
- Off-topic questions get a polite redirect (no tool calls)

## Session Memory

Each conversation is persisted as a JSON file in `sessions/`:

- **Conversation buffer** — last 20 messages (configurable), system prompt always preserved
- **Slot store** — extracted customer context (name, plan, etc.) injected into the system prompt so the LLM doesn't re-ask
- **Auto-generated IDs** — `sess_{uuid4_hex[:8]}`
- **Persistence** — survives container restarts via Docker named volume

## Knowledge Base

25 curated articles across 5 categories:

| Category | Articles | Examples |
|----------|----------|---------|
| Billing | 6 | Plan pricing, invoices, upgrades, refunds |
| Features | 4 | Projects, Kanban boards, automations, CSV export |
| Integrations | 5 | Slack, Google Calendar, GitHub, Zapier, API |
| Troubleshooting | 5 | Login issues, sync errors, performance |
| Account Management | 5 | Team members, 2FA, permissions, data export |

Articles contain specific, verifiable facts (Pro = $29/month, Enterprise = $99/month, Free = 3 members) to enable evaluation of factual accuracy.

## Configuration

All settings are env-var driven. See `.env.example` for the full list.

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `MESH_API_KEY` | **Yes** | — | MeshAPI key for LLM access |
| `MESH_API_BASE_URL` | No | `https://api.meshapi.ai/v1` | LLM API base URL |
| `LLM_MODEL` | No | `anthropic/claude-3.7-sonnet` | Model identifier |
| `MAX_TOOL_CALLS_PER_TURN` | No | `5` | Loop guard — max tool calls per turn |
| `CONVERSATION_BUFFER_SIZE` | No | `20` | Max messages in session memory |
| `SESSION_TTL_HOURS` | No | `24` | Session time-to-live |
| `DB_PATH` | No | `storage/taskflow.db` | SQLite database path |
| `LOG_LEVEL` | No | `INFO` | `DEBUG` = human-readable logs, else JSON |

## Reliability Features

| Feature | Implementation | What it prevents |
|---------|---------------|-----------------|
| Retry with backoff | tenacity: 3 attempts, 1–8s exponential | Transient LLM API failures |
| Tool error containment | All errors → `{success: false, error: "..."}` | Agent crashes from bad tool calls |
| Loop guard | Max 5 tool calls per turn | Infinite tool-calling loops |
| FTS5 fallback | LIKE-based search on FTS5 syntax errors | Search failures on edge-case queries |
| Conversation truncation | System prompt always preserved, oldest dropped | Context window overflow |
| Duplicate ticket detection | Same user + summary within 1 hour | Redundant ticket creation |
| Graceful LLM failure | Returns friendly error message after retries exhausted | Hard crashes surfacing to user |
| Input sanitization | FTS5 special chars stripped from queries | SQL injection / query syntax errors |

## Development

### Install Dev Dependencies

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install fastapi "uvicorn[standard]" openai pydantic pydantic-settings structlog tenacity python-dotenv pytest pytest-asyncio httpx
```

### Run Tests

```bash
PYTHONPATH=src python3 -m pytest tests/ -v
```

## Troubleshooting

| Issue | Cause | Fix |
|-------|-------|-----|
| `APIConnectionError` on chat | Wrong API base URL | Verify `MESH_API_BASE_URL=https://api.meshapi.ai/v1` in `.env` |
| `"I'm having trouble processing your request"` | LLM call failed after 3 retries | Check API key validity and network connectivity |
| FTS5 search returns 0 results | Multi-word queries default to AND | Fixed: words are OR-joined. Re-seed if using old schema |
| `metadata-generation-failed` on `pip install -e .` | hatchling version mismatch with Python 3.13 | Use direct `pip install` instead of editable mode |
| Docker build fails | Docker daemon not running | Start Docker Desktop first |
| Container unhealthy | App not started yet | Wait for healthcheck (15s start period, 10s interval) |

## Project Structure

```
taskflow-support-agent/
├── pyproject.toml              # Dependencies and project metadata
├── Dockerfile                  # Multi-stage build, non-root user
├── docker-compose.yml          # Single service + named volumes + healthcheck
├── .env.example                # All configurable env vars
├── data/
│   └── seed_kb.json            # 25 KB articles (5 categories)
├── scripts/
│   └── seed_db.py              # Idempotent DB seeder
└── src/app/
    ├── main.py                 # FastAPI app factory + lifespan
    ├── config.py               # pydantic-settings configuration
    ├── models.py               # Pydantic domain + API models
    ├── db.py                   # SQLite schema + connection manager
    ├── agent.py                # LLM tool-use loop with retry + guards
    ├── tools.py                # search_knowledge_base + manage_ticket
    ├── memory.py               # Session memory (buffer + slots)
    ├── prompts.py              # System prompt + tool schemas
    ├── observability.py        # structlog JSON/console logging
    └── api/
        ├── routes.py           # /chat, /health, /session endpoints
        └── demo/
            └── index.html      # Chat UI
```
