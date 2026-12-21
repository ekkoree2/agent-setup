import json
import os
from pathlib import Path
from typing import Any

from src.chats.base import Chat
from src.models import Gateway
from src.utils import load_text


class AgyChat(Chat):
    name: str = "agy"

    def get_prompt(self) -> str:
        if self.payload.get("invocationNum") != 0 or self._is_answered():
            return ""
        return str(self.payload.get("lastUserInput") or "")

    def get_api(self) -> Gateway | None:
        path = self.state / "bin" / "agy.cmd"
        if not path.is_file():
            return None
        text = load_text(path)
        return next((item for item in Gateway if f"--api {item.key}" in text), Gateway.UNUSED)

    def get_chat_id(self) -> str:
        chat_id = str(self.payload.get("conversationId") or "")
        root_id = str(self.payload.get("rootConversationId") or chat_id)
        return chat_id if chat_id == root_id else ""

    def can_restart(self) -> bool:
        if self.is_gui or not (self.state / "bin" / "agy.cmd").is_file():
            return False
        folder = self.state / "bin"
        return any(entry and Path(entry) == folder for entry in os.environ.get("PATH", "").split(os.pathsep))

    def get_tip(self, current: Gateway | None, wanted: Gateway | None) -> str:
        folder = self.state / "bin"
        entries = os.environ.get("PATH", "").split(os.pathsep)
        if wanted is not None and not any(entry and Path(entry) == folder for entry in entries):
            return "restart the app to move" if self.is_gui else "open a new terminal and start agy there to move"
        if self.is_gui:
            return f"start a new chat to move, this chat stays on {self._get_name(current)}"
        return "close agy and start it again to move"

    def get_warning(self, gateway: Gateway) -> str:
        return f"{gateway.title} is a third party, it can read new chats and old ones you continue there"

    def get_block(self, text: str) -> dict[str, Any]:
        message = {"errorMessage": {"userMessage": text}}
        return {"injectSteps": [message], "terminationBehavior": "terminate"}

    def _is_answered(self) -> bool:
        path = Path(str(self.payload.get("transcriptPath") or ""))
        rows: list[dict[str, Any]] = [json.loads(line) for line in load_text(path).splitlines()]
        asked = [index for index, row in enumerate(rows) if row.get("source") == "USER_EXPLICIT"]
        later = rows[asked[-1] :] if asked else []
        return any(row.get("source") == "MODEL" or row.get("type") == "ERROR_MESSAGE" for row in later)
