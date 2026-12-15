from typing import Any

from src.chats.base import Chat, gui
from src.models import Gateway
from src.utils import load_json


class CodexChat(Chat):
    name: str = "codex"

    def get_prompt(self) -> str:
        if self.payload.get("agent_id"):
            return ""
        return str(self.payload.get("prompt") or "")

    def get_api(self) -> Gateway | None:
        path = self.state / "switch" / "codex.json"
        if not path.is_file():
            return None
        key = str(load_json(path).get("api") or Gateway.UNUSED.key)
        return Gateway.from_key(key) if Gateway.has_key(key) else Gateway.UNUSED

    def get_tip(self, current: Gateway | None, wanted: Gateway | None) -> str:
        if self.is_gui:
            return f"start a new chat to move, this chat stays on {self._get_name(current)} (restart the app to see its models)"
        return f"close codex and start it again to move, this window stays on {self._get_name(current)}"

    def get_warning(self, gateway: Gateway) -> str:
        return f"{gateway.title} is a third party, it can read what you send in {self.place}"

    def get_block(self, text: str) -> dict[str, Any]:
        return gui.get_codex_block(text)
