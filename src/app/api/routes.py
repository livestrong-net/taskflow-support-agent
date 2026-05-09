"""API routes: /chat, /health, /session/{id}."""

import structlog
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.agent import run_agent_turn
from app.memory import ConversationMemory
from app.models import ChatRequest, ChatResponse

log = structlog.get_logger()
router = APIRouter()


@router.get("/health")
async def health():
    return {"status": "ok"}


@router.post("/chat", response_model=ChatResponse)
async def chat(request: ChatRequest):
    memory = ConversationMemory(session_id=request.session_id)

    log.info(
        "chat_request",
        session_id=memory.session_id,
        message_preview=request.message[:80],
    )

    response_text, tool_calls = run_agent_turn(request.message, memory)

    return ChatResponse(
        response=response_text,
        session_id=memory.session_id,
        tool_calls_made=tool_calls,
    )


@router.get("/session/{session_id}")
async def get_session(session_id: str):
    memory = ConversationMemory(session_id=session_id)
    return {
        "session_id": memory.session_id,
        "slots": memory.slots,
        "message_count": len(memory.messages),
        "created_at": memory.created_at,
        "last_active": memory.last_active,
    }
