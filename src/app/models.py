from __future__ import annotations

import json
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


# ── Enums ────────────────────────────────────────────────────

class Priority(str, Enum):
    low = "low"
    medium = "medium"
    high = "high"


class TicketStatus(str, Enum):
    open = "open"
    in_progress = "in_progress"
    resolved = "resolved"
    closed = "closed"


class TicketAction(str, Enum):
    create = "create"
    get = "get"
    update = "update"
    list = "list"


# ── Domain Models ────────────────────────────────────────────

class Article(BaseModel):
    id: str
    title: str
    content: str
    category: str
    score: float = 0.0


class Ticket(BaseModel):
    id: str
    user_id: str
    status: TicketStatus = TicketStatus.open
    priority: Priority = Priority.medium
    summary: str
    created_at: str
    updated_at: str
    notes: list[str] = Field(default_factory=list)


class Customer(BaseModel):
    id: str
    name: str
    email: str
    plan: str
    created_at: str


# ── Tool Results ─────────────────────────────────────────────

class SearchResult(BaseModel):
    success: bool
    articles: list[Article] = Field(default_factory=list)
    error: str | None = None


class TicketResult(BaseModel):
    success: bool
    ticket: Ticket | None = None
    tickets: list[Ticket] | None = None
    error: str | None = None


# ── API Models ───────────────────────────────────────────────

class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None


class ChatResponse(BaseModel):
    response: str
    session_id: str
    tool_calls_made: list[str] = Field(default_factory=list)
