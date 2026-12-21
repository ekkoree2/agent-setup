import json
import re
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from src.chats.base import Chat, gui, keys
from src.models import Gateway
from src.utils import load_json


class CodexChat(Chat):
    name: str = "codex"
    is_pick: bool = False
    is_moved: bool = False

    def get_reply(self) -> dict[str, Any]:
        if self.payload.get("agent_id"):
            return {}
        pick = self._take_pick()
        reply = super().get_reply()
        if reply:
            return reply
        text = self._switch_pick(pick) if pick else ""
        if self.payload.get("hook_event_name") == "SessionEnd" or not self._is_picked():
            return {}
        if self.is_moved:
            return self.get_block(f"{text}\nyour message is sent there")
        stay = f"on-{self._get_provider()}" if Gateway.has_key(self._get_provider()) else "standard"
        return self.get_block(f"{text or 'close codex and start it again to move'}\nmessage not sent, type /{stay} first to keep using this window")

    def _take_pick(self) -> str:
        path = self.state.parent / ".codex" / "config.toml"
        if not path.is_file():
            return ""
        text = path.read_bytes().decode("utf-8")
        found = re.search(r'(?m)^service_tier = "(unused|exp|own)"\r?\n?', text)
        if not found or "\n[" in text[:found.start()]:
            return ""
        path.write_bytes((text[:found.start()] + text[found.end():]).encode("utf-8"))
        return found[1]

    def restart(self) -> bool:
        is_open = self.payload.get("hook_event_name") != "SessionEnd" and (not self.is_pick or self._is_picked())
        try:
            chat_id = self._copy_chat() if is_open and self.can_restart() else ""
        except (OSError, ValueError, KeyError):
            chat_id = ""
        is_moved = bool(chat_id) and keys.restart(self.name, chat_id, self.get_prompt() if self.is_pick else "")
        self.is_moved = self.is_pick and is_moved
        return is_moved

    def _read_chat(self, path: Path, end: int | None = None) -> list[dict[str, Any]]:
        lines: list[dict[str, Any]] = [json.loads(line) for line in path.read_bytes()[:end].splitlines() if line.strip()]
        base: dict[str, Any] = lines[0]["payload"].get("history_base") or {}
        if not base:
            return lines
        folder = self.state.parent / ".codex" / "sessions"
        parent = next(folder.rglob(f"*{base['thread_id']}.jsonl"), folder)
        return [lines[0], *self._read_chat(parent, base["end_byte_offset"])[1:], *lines[1:]]

    def _get_item(self, item: dict[str, Any]) -> dict[str, Any] | None:
        kind = str(item.get("type"))
        if kind not in ("message", "function_call", "function_call_output", "custom_tool_call", "custom_tool_call_output"):
            return None
        item = {key: value for key, value in item.items() if key in ("role", "content", "call_id", "name", "arguments", "output", "input")}
        if kind == "custom_tool_call":
            item["arguments"] = json.dumps({"input": item.pop("input", "")})
        return {"type": kind.replace("custom_tool_call", "function_call"), **item}

    def _copy_chat(self) -> str:
        path = Path(str(self.payload.get("transcript_path") or ""))
        if not path.is_file():
            return ""
        lines = self._read_chat(path)
        chat_id = str(uuid.uuid4())
        config = (self.state.parent / ".codex" / "config.toml").read_text(encoding="utf-8")
        found = re.search(r'(?m)^model_provider = "([^"]+)"', re.split(r"(?m)^\[", config)[0])
        meta = {
            key: value
            for key, value in lines[0]["payload"].items()
            if key in ("timestamp", "cwd", "originator", "cli_version", "source", "thread_source", "git")
        }
        provider = found.group(1) if found else "openai"
        meta.update({"id": chat_id, "session_id": chat_id, "model_provider": provider, "history_mode": "paginated"})
        if Gateway.has_key(provider):
            meta["multi_agent_version"] = "disabled"
        copy = [{"timestamp": lines[0]["timestamp"], "type": "session_meta", "payload": meta}]
        for line in lines[1:]:
            data = line["payload"]
            if data.get("type") == "task_started" and data.get("turn_id") == self.payload.get("turn_id"):
                break
            if line["type"] == "response_item":
                data = self._get_item(data)
            elif line["type"] != "event_msg" or data.get("type") == "thread_settings_applied":
                continue
            if data:
                copy.append({"timestamp": line["timestamp"], "type": line["type"], "payload": data})
        text = "".join(f"{json.dumps({**line, 'ordinal': i}, ensure_ascii=False)}\n" for i, line in enumerate(copy))
        path.with_name(f"rollout-{time.strftime('%Y-%m-%dT%H-%M-%S')}-{chat_id}.jsonl").write_bytes(text.encode("utf-8", "surrogatepass"))
        return chat_id

    def _switch_pick(self, pick: str) -> str:
        self.is_pick = True
        try:
            if pick == "own":
                return self._switch(self.get_api() or Gateway.UNUSED, "off")
            return self._switch(Gateway.from_key(pick), "on")
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            return f"switch failed, run setup.bat again\n{error}"

    def _get_settings(self) -> dict[str, Any]:
        path = Path(str(self.payload.get("transcript_path") or ""))
        if not path.is_file():
            return {}
        with path.open(encoding="utf-8", errors="replace") as file:
            lines = [line for line in file if '"thread_settings_applied"' in line]
        for line in reversed(lines):
            data: dict[str, Any] = json.loads(line).get("payload", {})
            if data.get("type") == "thread_settings_applied":
                return data["thread_settings"]
        return {}

    def _get_provider(self) -> str:
        return str(self._get_settings().get("model_provider_id") or "")

    def _is_picked(self) -> bool:
        pick = self._get_settings().get("service_tier")
        return pick in ("unused", "exp", "own") and pick != self._get_provider() and (pick != "own" or Gateway.has_key(self._get_provider()))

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

    def get_chat_id(self) -> str:
        return str(self.payload.get("session_id") or "")

    def get_tip(self, current: Gateway | None, wanted: Gateway | None) -> str:
        if self.is_gui:
            return f"start a new chat to move, this chat stays on {self._get_name(current)} (restart the app to see its models)"
        return f"close codex and start it again to move, this window stays on {self._get_name(current)}"

    def get_warning(self, gateway: Gateway) -> str:
        return f"{gateway.title} is a third party, it can read what you send in {self.place}"

    def get_block(self, text: str) -> dict[str, Any]:
        return gui.get_codex_block(text)
