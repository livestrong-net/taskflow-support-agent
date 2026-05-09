"""Session memory: conversation buffer + slot store.

Persisted as JSON files keyed by session_id.
Handles truncation to keep conversation within LLM context limits.
"""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

import structlog

from app.config import settings

log = structlog.get_logger()

SESSION_DIR = Path(settings.session_dir)


class ConversationMemory:
    """Manages per-session conversation history and extracted slots."""

    def __init__(self, session_id: str | None = None):
        self.session_id = session_id or f"sess_{uuid.uuid4().hex[:8]}"
        self.messages: list[dict] = []
        self.slots: dict[str, str] = {}
        self.created_at = datetime.now(timezone.utc).isoformat()
        self.last_active = self.created_at
        self._load()

    def _load(self) -> None:
        """Load existing session from disk, if any."""
        path = self._session_path()
        if path.exists():
            try:
                data = json.loads(path.read_text())
                self.messages = data.get("messages", [])
                self.slots = data.get("slots", {})
                self.created_at = data.get("created_at", self.created_at)
                self.last_active = data.get("last_active", self.last_active)
                log.info("session_loaded", session_id=self.session_id, is_new=False)
            except (json.JSONDecodeError, KeyError) as e:
                log.warning("session_load_failed", session_id=self.session_id, error=str(e))
                # Start fresh on corrupt session
                self.messages = []
                self.slots = {}
        else:
            log.info("session_loaded", session_id=self.session_id, is_new=True)

    def append(self, message: dict) -> None:
        """Add a message and truncate if over buffer size."""
        self.messages.append(message)
        self.last_active = datetime.now(timezone.utc).isoformat()
        self._truncate()

    def _truncate(self) -> None:
        """Keep buffer within limits. System prompt is always preserved."""
        max_size = settings.conversation_buffer_size
        if len(self.messages) <= max_size:
            return

        system_msgs = [m for m in self.messages if m.get("role") == "system"]
        non_system = [m for m in self.messages if m.get("role") != "system"]

        keep = max_size - len(system_msgs)
        if keep > 0:
            self.messages = system_msgs + non_system[-keep:]
        else:
            self.messages = system_msgs[-max_size:]

        log.info("session_truncated", session_id=self.session_id, message_count=len(self.messages))

    def update_slot(self, key: str, value: str) -> None:
        """Store a named fact extracted from conversation."""
        self.slots[key] = value

    def get_slot(self, key: str) -> str | None:
        return self.slots.get(key)

    def to_llm_messages(self) -> list[dict]:
        """Return message list in the format expected by the OpenAI SDK."""
        return self.messages.copy()

    def persist(self) -> None:
        """Write session state to disk."""
        SESSION_DIR.mkdir(parents=True, exist_ok=True)
        path = self._session_path()
        data = {
            "session_id": self.session_id,
            "created_at": self.created_at,
            "last_active": self.last_active,
            "messages": self.messages,
            "slots": self.slots,
        }
        path.write_text(json.dumps(data, indent=2, default=str))

    def _session_path(self) -> Path:
        SESSION_DIR.mkdir(parents=True, exist_ok=True)
        return SESSION_DIR / f"{self.session_id}.json"
