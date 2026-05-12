"""Agent core: LLM tool-use loop with reliability guards.

Flow per turn:
  1. Inject/update system prompt with current session slots
  2. Append user message to memory
  3. Call LLM → if tool_calls, dispatch and feed results back → repeat
  4. When LLM returns text (no tool calls), that's the final response
  5. Persist memory

Guards:
  - Max 5 tool calls per turn (prevents infinite loops)
  - Exponential backoff retry on LLM API errors
  - Tool errors are returned as structured results (LLM self-corrects)
"""

import json
import time

import openai
import structlog
from openai import OpenAI
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.config import settings
from app.memory import ConversationMemory
from app.prompts import TOOL_SCHEMAS, build_system_prompt
from app.tools import manage_ticket, search_knowledge_base

log = structlog.get_logger()

_client: OpenAI | None = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(
            api_key=settings.mesh_api_key,
            base_url=settings.mesh_api_base_url,
        )
    return _client


TOOL_DISPATCH = {
    "search_knowledge_base": search_knowledge_base,
    "manage_ticket": manage_ticket,
}


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(min=1, max=8),
    retry=retry_if_exception_type(
        (
            openai.RateLimitError,
            openai.APIConnectionError,
            openai.APITimeoutError,
            openai.InternalServerError,
        )
    ),
)
def _call_llm(messages: list[dict], tools: list[dict]):
    """Call the LLM with retry on transient errors."""
    return _get_client().chat.completions.create(
        model=settings.llm_model,
        messages=messages,
        tools=tools,
        temperature=0.1,
    )


def run_agent_turn(user_message: str, memory: ConversationMemory) -> tuple[str, list[str]]:
    """Process one user turn. Returns (response_text, tool_names_called)."""
    start = time.monotonic()

    # Ensure system prompt is present and up-to-date with latest slots
    system_prompt = build_system_prompt(memory.slots)
    if not memory.messages or memory.messages[0].get("role") != "system":
        memory.messages.insert(0, {"role": "system", "content": system_prompt})
    else:
        memory.messages[0]["content"] = system_prompt

    memory.append({"role": "user", "content": user_message})

    tool_calls_made: list[str] = []
    tool_call_count = 0

    while tool_call_count < settings.max_tool_calls_per_turn:
        # ── Call LLM ──────────────────────────────────────────
        try:
            response = _call_llm(memory.to_llm_messages(), TOOL_SCHEMAS)
        except Exception as e:
            log.error("llm_call_failed", error=str(e), retries_exhausted=True)
            error_msg = (
                "I'm having trouble processing your request right now. "
                "Please try again in a moment."
            )
            memory.append({"role": "assistant", "content": error_msg})
            memory.persist()
            return error_msg, tool_calls_made

        choice = response.choices[0]

        # ── Text response (no tool calls) → done ─────────────
        if choice.finish_reason == "stop" or not choice.message.tool_calls:
            response_text = choice.message.content or "I'm sorry, I couldn't generate a response."
            memory.append({"role": "assistant", "content": response_text})
            memory.persist()

            duration_ms = int((time.monotonic() - start) * 1000)
            log.info(
                "agent_response",
                session_id=memory.session_id,
                tool_calls=tool_calls_made,
                duration_ms=duration_ms,
            )
            return response_text, tool_calls_made

        # ── Tool calls → dispatch ─────────────────────────────
        # Add assistant message with tool_calls to memory
        assistant_msg: dict = {"role": "assistant", "content": choice.message.content}
        assistant_msg["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.function.name,
                    "arguments": tc.function.arguments,
                },
            }
            for tc in choice.message.tool_calls
        ]
        memory.append(assistant_msg)

        for tc in choice.message.tool_calls:
            tool_name = tc.function.name
            tool_call_count += 1
            tool_calls_made.append(tool_name)

            log.info("tool_called", tool_name=tool_name, call_count=tool_call_count)

            result = _execute_tool(tool_name, tc.function.arguments)

            memory.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": result,
            })

    # ── Hit max tool calls → graceful fallback ────────────────
    log.warning("max_tool_calls_exceeded", count=tool_call_count, session_id=memory.session_id)
    fallback = (
        "I've done quite a bit of searching but couldn't fully resolve this. "
        "Let me create a ticket so our team can look into it directly."
    )
    memory.append({"role": "assistant", "content": fallback})
    memory.persist()
    return fallback, tool_calls_made


def _execute_tool(tool_name: str, raw_arguments: str) -> str:
    """Dispatch a tool call and return the result as a JSON string.

    Never raises — all errors are captured as structured error responses.
    """
    if tool_name not in TOOL_DISPATCH:
        return json.dumps({"success": False, "error": f"Unknown tool: {tool_name}"})

    try:
        args = json.loads(raw_arguments)
    except json.JSONDecodeError:
        return json.dumps({"success": False, "error": "Invalid tool arguments (malformed JSON)"})

    try:
        start = time.monotonic()
        result = TOOL_DISPATCH[tool_name](**args)
        duration_ms = int((time.monotonic() - start) * 1000)
        result_json = result.model_dump_json()

        log.info("tool_returned", tool_name=tool_name, duration_ms=duration_ms)
        return result_json

    except TypeError as e:
        # Wrong/missing arguments for the tool function
        log.warning("tool_bad_args", tool_name=tool_name, error=str(e))
        return json.dumps({"success": False, "error": f"Invalid arguments: {e}"})
    except Exception as e:
        log.error("tool_execution_failed", tool_name=tool_name, error=str(e))
        return json.dumps({"success": False, "error": f"Tool execution failed: {e}"})
