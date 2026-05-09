"""Tool implementations: search_knowledge_base + manage_ticket.

Every tool returns a Pydantic model (SearchResult / TicketResult).
Tools NEVER raise exceptions to the agent — all errors are captured
and returned as structured error responses so the LLM can self-correct.
"""

import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

import structlog

from app.db import get_connection
from app.models import (
    Article,
    Priority,
    SearchResult,
    Ticket,
    TicketResult,
    TicketStatus,
)

log = structlog.get_logger()


# ── Tool 1: Knowledge Base Search ────────────────────────────


def search_knowledge_base(query: str) -> SearchResult:
    """Search TaskFlow KB via FTS5. Returns top-3 matches."""
    try:
        # Sanitize: strip FTS5 special chars to prevent query syntax errors
        safe_query = re.sub(r"[^\w\s]", " ", query)
        # Join words with OR so any matching term returns results
        words = safe_query.split()
        safe_query = " OR ".join(words) if words else ""

        if not safe_query.strip():
            return SearchResult(success=True, articles=[])

        with get_connection() as conn:
            rows = conn.execute(
                """SELECT article_id, title, content, category, rank
                   FROM articles_fts
                   WHERE articles_fts MATCH ?
                   ORDER BY rank
                   LIMIT 3""",
                (safe_query,),
            ).fetchall()

        articles = [
            Article(
                id=row["article_id"],
                title=row["title"],
                content=row["content"],
                category=row["category"],
                score=round(abs(row["rank"]), 2),
            )
            for row in rows
        ]

        log.info("kb_search", query=safe_query, result_count=len(articles))
        return SearchResult(success=True, articles=articles)

    except sqlite3.OperationalError as e:
        log.warning("kb_search_fts_error", query=query, error=str(e))
        # FTS5 query syntax error — retry with individual word matching
        try:
            return _fallback_search(query)
        except Exception:
            return SearchResult(success=False, error="KB search failed")
    except Exception as e:
        log.error("kb_search_failed", query=query, error=str(e))
        return SearchResult(success=False, error="KB temporarily unavailable")


def _fallback_search(query: str) -> SearchResult:
    """LIKE-based fallback when FTS5 query fails."""
    words = re.findall(r"\w+", query.lower())
    if not words:
        return SearchResult(success=True, articles=[])

    with get_connection() as conn:
        # Search for any word match in title or content
        conditions = " OR ".join(
            ["(LOWER(title) LIKE ? OR LOWER(content) LIKE ?)"] * len(words)
        )
        params = []
        for w in words:
            params.extend([f"%{w}%", f"%{w}%"])

        rows = conn.execute(
            f"""SELECT id, title, content, category
                FROM articles
                WHERE {conditions}
                LIMIT 3""",
            params,
        ).fetchall()

    articles = [
        Article(
            id=row["id"],
            title=row["title"],
            content=row["content"],
            category=row["category"],
            score=0.0,
        )
        for row in rows
    ]
    log.info("kb_fallback_search", word_count=len(words), result_count=len(articles))
    return SearchResult(success=True, articles=articles)


# ── Tool 2: Ticket Management ────────────────────────────────


def manage_ticket(
    action: str,
    ticket_id: str | None = None,
    user_id: str | None = None,
    issue_summary: str | None = None,
    priority: str = "medium",
    note: str | None = None,
) -> TicketResult:
    """CRUD operations on support tickets."""
    try:
        if action == "create":
            return _create_ticket(user_id, issue_summary, priority)
        elif action == "get":
            return _get_ticket(ticket_id)
        elif action == "update":
            return _update_ticket(ticket_id, note)
        elif action == "list":
            return _list_tickets(user_id)
        else:
            return TicketResult(success=False, error=f"Unknown action: {action}")
    except sqlite3.Error as e:
        log.error("ticket_db_error", action=action, error=str(e))
        return TicketResult(success=False, error="Ticket system temporarily unavailable")
    except Exception as e:
        log.error("ticket_error", action=action, error=str(e))
        return TicketResult(success=False, error="Ticket operation failed")


def _create_ticket(
    user_id: str | None, issue_summary: str | None, priority: str
) -> TicketResult:
    if not user_id or not issue_summary:
        return TicketResult(
            success=False,
            error="Both user_id and issue_summary are required to create a ticket",
        )

    # Validate priority
    try:
        p = Priority(priority)
    except ValueError:
        p = Priority.medium

    with get_connection() as conn:
        # Duplicate check: same user + similar summary within 1 hour
        one_hour_ago = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        existing = conn.execute(
            "SELECT * FROM tickets WHERE user_id = ? AND summary = ? AND created_at > ?",
            (user_id, issue_summary, one_hour_ago),
        ).fetchone()

        if existing:
            log.info("ticket_duplicate_detected", user_id=user_id)
            return TicketResult(success=True, ticket=_row_to_ticket(existing))

        tid = f"TKT-{uuid.uuid4().hex[:6].upper()}"
        now = datetime.now(timezone.utc).isoformat()

        conn.execute(
            "INSERT INTO tickets (id, user_id, status, priority, summary, created_at, updated_at, notes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (tid, user_id, "open", p.value, issue_summary, now, now, "[]"),
        )

    log.info("ticket_created", ticket_id=tid, user_id=user_id, priority=p.value)
    return TicketResult(
        success=True,
        ticket=Ticket(
            id=tid,
            user_id=user_id,
            status=TicketStatus.open,
            priority=p,
            summary=issue_summary,
            created_at=now,
            updated_at=now,
            notes=[],
        ),
    )


def _get_ticket(ticket_id: str | None) -> TicketResult:
    if not ticket_id:
        return TicketResult(success=False, error="ticket_id is required for get")

    with get_connection() as conn:
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()

    if not row:
        return TicketResult(success=False, error=f"Ticket {ticket_id} not found")

    return TicketResult(success=True, ticket=_row_to_ticket(row))


def _update_ticket(ticket_id: str | None, note: str | None) -> TicketResult:
    if not ticket_id:
        return TicketResult(success=False, error="ticket_id is required for update")

    with get_connection() as conn:
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if not row:
            return TicketResult(success=False, error=f"Ticket {ticket_id} not found")

        now = datetime.now(timezone.utc).isoformat()
        if note:
            notes = json.loads(row["notes"])
            notes.append(note)
            conn.execute(
                "UPDATE tickets SET notes = ?, updated_at = ? WHERE id = ?",
                (json.dumps(notes), now, ticket_id),
            )

        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()

    log.info("ticket_updated", ticket_id=ticket_id)
    return TicketResult(success=True, ticket=_row_to_ticket(row))


def _list_tickets(user_id: str | None) -> TicketResult:
    with get_connection() as conn:
        if user_id:
            rows = conn.execute(
                "SELECT * FROM tickets WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM tickets ORDER BY created_at DESC LIMIT 20"
            ).fetchall()

    tickets = [_row_to_ticket(r) for r in rows]
    log.info("ticket_list", user_id=user_id, count=len(tickets))
    return TicketResult(success=True, tickets=tickets)


def _row_to_ticket(row: sqlite3.Row) -> Ticket:
    return Ticket(
        id=row["id"],
        user_id=row["user_id"],
        status=TicketStatus(row["status"]),
        priority=Priority(row["priority"]),
        summary=row["summary"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        notes=json.loads(row["notes"]),
    )
