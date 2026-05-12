# Architecture Decision Document

## 1. Overview

TaskFlow Support Agent is a conversational AI agent for customer support. It answers questions from a knowledge base, creates/manages support tickets, and maintains session memory across multi-turn conversations.

**Core constraint from the brief:** "Reliability over complexity."

Every architectural decision below was made to maximize reliability — defined as: the agent completes the user's task correctly, avoids fabrication, and fails gracefully when it can't help.

## 2. Architecture

```
┌─────────────────────────────────────────────────────┐
│                   FastAPI App                        │
│                                                     │
│  POST /chat ─→ ConversationMemory ─→ Agent Loop     │
│                                     │               │
│                          ┌──────────┴──────────┐    │
│                          │   LLM (Claude/GPT)   │    │
│                          │   via MeshAPI         │    │
│                          └──────────┬──────────┘    │
│                                     │               │
│                          tool_calls │ text response  │
│                          ┌──────────┴──────────┐    │
│                          │   Tool Dispatcher    │    │
│                          └──┬──────────────┬───┘    │
│                             │              │        │
│                  ┌──────────┴──┐  ┌───────┴──────┐ │
│                  │ KB Search   │  │ Ticket Mgmt  │ │
│                  │ (FTS5)      │  │ (CRUD)       │ │
│                  └──────┬──────┘  └───────┬──────┘ │
│                         │                 │        │
│                  ┌──────┴─────────────────┴──────┐ │
│                  │         SQLite (WAL)           │ │
│                  └───────────────────────────────┘ │
│                                                     │
│  Session Memory: JSON files (sessions/*.json)       │
└─────────────────────────────────────────────────────┘
```

## 3. Key Decisions

### 3.1 Plain OpenAI SDK over LangChain/LangGraph

**Decision:** Use the OpenAI Python SDK directly with a manual tool-use loop.

**Rationale:**
- The agent has exactly 2 tools. A framework adds dependency surface without proportional value.
- The tool loop is ~40 lines. Every line is auditable — critical for reliability.
- No hidden prompt injection from framework internals.
- Easier to instrument (structlog at every decision point).

**Trade-off:** No built-in streaming, memory abstractions, or chain composition. Acceptable for a 2-tool agent.

### 3.2 SQLite FTS5 over Embeddings + Vector DB

**Decision:** Use SQLite's FTS5 (full-text search) for knowledge base retrieval instead of embeddings.

**Rationale:**
- 25 articles — embedding-based retrieval is overkill.
- FTS5 is built into SQLite — zero infrastructure, zero latency for embedding generation.
- Deterministic ranking (BM25) — easier to debug than cosine similarity.
- With OR-joined query terms, recall is high for our article set.
- Fallback to LIKE-based search if FTS5 query syntax fails.

**Trade-off:** Semantic understanding is weaker. "How do I change my subscription?" won't match "Canceling Your TaskFlow Subscription" as well as embeddings would. For 25 well-titled articles, this is acceptable.

### 3.3 Session Memory as JSON Files

**Decision:** Persist conversation state as JSON files on disk, not in Redis or a database.

**Rationale:**
- No additional infrastructure (Redis, Postgres).
- JSON files are human-readable — debuggable by `cat sessions/sess_xyz.json`.
- Docker named volumes provide persistence across restarts.
- Session state is small (20 messages × ~200 bytes = ~4KB per session).

**Trade-off:** No TTL-based expiry (would need a cron job). No atomic concurrent access (acceptable for single-user-per-session). Won't scale past ~10K concurrent sessions without a real store.

### 3.4 Tools Never Raise Exceptions

**Decision:** All tool functions return structured `{success, data, error}` responses. They never raise exceptions to the agent loop.

**Rationale:**
- An unhandled exception in a tool would crash the agent turn and return a generic error.
- Structured error responses let the LLM self-correct. Example: if `manage_ticket(get, ticket_id="bad")` returns `{success: false, error: "Ticket not found"}`, the LLM can tell the user "I couldn't find that ticket."
- This is the single most impactful reliability pattern in the codebase.

### 3.5 Max Tool Calls Per Turn (Loop Guard)

**Decision:** Hard limit of 5 tool calls per turn. After 5, the agent returns a fallback message.

**Rationale:**
- Prevents infinite loops if the LLM keeps calling tools without converging.
- 5 is generous — normal turns use 1–2 tool calls.
- The fallback message is user-friendly, not an error.

### 3.6 System Prompt with 4-Case Decision Logic

**Decision:** Encode explicit decision logic in the system prompt rather than relying on the LLM's judgment.

**Rationale:**
- LLMs are more reliable when given decision trees than open-ended instructions.
- The 4 cases cover every user intent: KB question, escalation, ticket lookup, unknown topic.
- Explicit instruction to "always search KB first" prevents premature ticket creation.
- Session slots are injected into the prompt so the LLM doesn't re-ask for known context.

### 3.7 Retry with Exponential Backoff

**Decision:** Retry LLM calls 3 times with exponential backoff (1s, 2s, 4s) on transient errors.

**Rationale:**
- MeshAPI (proxy to Anthropic/OpenAI) has transient 500s, rate limits, and timeouts.
- 3 retries with backoff is the standard pattern. Total worst-case wait: ~7 seconds.
- Retries cover: `RateLimitError`, `APIConnectionError`, `APITimeoutError`, `InternalServerError`.
- After retries exhausted, the agent returns a polite fallback message — never an HTTP 500.

### 3.8 Duplicate Ticket Detection

**Decision:** Before creating a ticket, check if the same user submitted the same summary within the last hour.

**Rationale:**
- LLMs sometimes call `create_ticket` twice in the same turn (parallel tool calls).
- Users may re-submit the same issue if they think it didn't work.
- Returning the existing ticket is always correct and prevents clutter.

## 4. What I'd Change with More Time

1. **Embeddings for KB search** — FTS5 works for 25 articles but won't handle 500+ with diverse phrasing. I'd add a lightweight embedding model (e.g., `all-MiniLM-L6-v2`) with a Qdrant or ChromaDB store.

2. **Streaming responses** — The current agent waits for the full LLM response before returning. Streaming via SSE would improve perceived latency.

3. **Proper session expiry** — Add a background task that deletes session files older than `SESSION_TTL_HOURS`.

4. **Guardrails** — Input/output scanning for prompt injection and PII. Currently relies on the system prompt alone.

5. **Async agent loop** — The agent loop is synchronous. For production load, making the LLM calls and tool dispatches async would improve throughput.

## 5. Component Summary

| Component | File | Lines | Purpose |
|-----------|------|-------|---------|
| Agent loop | `agent.py` | ~80 | LLM ↔ tool dispatch loop with retry + guards |
| Tools | `tools.py` | ~150 | `search_knowledge_base` (FTS5) + `manage_ticket` (CRUD) |
| Memory | `memory.py` | ~90 | Conversation buffer + slot store, JSON persistence |
| Prompts | `prompts.py` | ~80 | System prompt + tool schemas |
| API | `routes.py` | ~40 | `/chat`, `/health`, `/session/{id}` |
| DB | `db.py` | ~50 | Schema, connection manager, WAL mode |
| Config | `config.py` | ~25 | pydantic-settings, env-var driven |
| Observability | `observability.py` | ~30 | structlog JSON/console logging |
| App factory | `main.py` | ~30 | FastAPI lifespan, exception handler, static mount |
