import subprocess
import sys
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from src.models import Gateway
from src.utils import load_json

sys.path.append(str(Path(__file__).resolve().parents[3] / "hooks"))

import gui
import keys


class Chat(ABC):
    name: str = ""

    def __init__(self, home: Path, payload: dict[str, Any]) -> None:
        self.state: Path = home / ".agent-setup"
        self.payload: dict[str, Any] = payload
        self.is_gui: bool = gui.is_gui(self.name)
        self.place: str = f"new {self.name} {'chats' if self.is_gui else 'windows'}"

    @abstractmethod
    def get_prompt(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def get_api(self) -> Gateway | None:
        raise NotImplementedError

    @abstractmethod
    def get_tip(self, current: Gateway | None, wanted: Gateway | None) -> str:
        raise NotImplementedError

    @abstractmethod
    def get_warning(self, gateway: Gateway) -> str:
        raise NotImplementedError

    def get_chat_id(self) -> str:
        return ""

    def can_restart(self) -> bool:
        return not self.is_gui

    def restart(self) -> bool:
        chat_id = self.get_chat_id()
        return self.can_restart() and bool(chat_id) and keys.restart(self.name, chat_id)

    @abstractmethod
    def get_block(self, text: str) -> dict[str, Any]:
        raise NotImplementedError

    def get_reply(self) -> dict[str, Any]:
        words = self.get_prompt().lower().split()
        if len(words) not in (1, 2):
            return {}
        is_cmd = words[0].startswith(("/", "$"))
        name = words[0].lstrip("/$")
        if not Gateway.has_key(name):
            return {}
        gateway = Gateway.from_key(name)
        if not gateway.fits(self.name):
            return {}
        ask = words[1] if len(words) == 2 else ("" if is_cmd else "status")
        extra = ("login", "logout") if gateway.is_web else ()
        if ask not in ("", "on", "off", "status", *extra):
            prefix = words[0][0]
            more = "".join(f", {prefix}{name} {item}" for item in extra)
            return self.get_block(f"use {prefix}{name}, {prefix}{name} on, {prefix}{name} off{more} or {prefix}{name} status") if is_cmd else {}
        try:
            if ask in extra or (gateway.is_web and ask != "off" and self.get_api() is not gateway and not self._has_web_login()):
                return self.get_block(self._run_web(ask))
            if gateway.is_web and ask == "status":
                return self.get_block(f"{self._switch(gateway, ask)}\n{self._call_web('status')}")
            return self.get_block(self._switch(gateway, ask))
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            return self.get_block(f"switch failed, run setup.bat again\n{error}")

    def _has_web_login(self) -> bool:
        return bool(load_json(self.state / "web" / "cookies.json").get("cookies", {}).get("__Secure-1PSID"))

    def _call_web(self, ask: str) -> str:
        command = [sys.executable, "-B", str(Path(__file__).resolve().parents[2] / "main.py"), "web", ask]
        run = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=40,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return f"{run.stdout}{run.stderr}".strip()

    def _run_web(self, ask: str) -> str:
        if ask == "logout":
            return self._call_web(ask)
        command = [sys.executable, "-B", str(Path(__file__).resolve().parents[2] / "main.py"), "web", "login"]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        for extra in (0x01000000, 0):
            try:
                subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags | extra)
                break
            except OSError:
                if not extra:
                    raise
        then = "type web on after that" if ask != "login" or self.get_api() is not Gateway.WEB else "new chats use it after that"
        return f"your browser restarts with your tabs in a moment and agy reads your google login from it, stay signed in. {then}"

    def _get_name(self, api: Gateway | None) -> str:
        return api.title if api else "your own login"

    def _switch(self, gateway: Gateway, ask: str) -> str:
        current = self.get_api()
        if ask == "status":
            return f"{self.place} use {self._get_name(current)}\ntype {gateway.key} on or {gateway.key} off to switch"
        if ask == "on":
            wanted: Gateway | None = gateway
        elif ask == "off":
            wanted = None
        else:
            wanted = None if current is gateway else gateway
        if wanted is current:
            return f"{self.place} already use {self._get_name(current)}"
        setup = load_json(self.state / "setup.json")
        api = wanted.key if wanted else "own"
        command = [setup["python"], "-B", setup["main"], "switch", "--only", self.name, "--api", api]
        run = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=50,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        after = self.get_api()
        if after is not wanted:
            output = f"{run.stdout}\n{run.stderr}".splitlines()
            marks = ("×", "error", *(f"{item.key}:" for item in Gateway))
            lines = [line.strip(" │") for line in output if any(mark in line.lower() for mark in marks)]
            return "\n".join([f"switch failed, {self.place} stay on {self._get_name(after)}", *lines])
        moved = self.restart()
        place = "this chat" if moved else self.place
        lines = [f"{place} uses {self._get_name(wanted)} now", "" if moved else self.get_tip(current, wanted)]
        if moved:
            lines[0] = f"reopening this chat on {self._get_name(wanted)}"
            lines[1] = f"if it does not reopen, start {self.name} again to load its models"
        if wanted is not None:
            lines.append(self.get_warning(wanted))
        return "\n".join(lines)
