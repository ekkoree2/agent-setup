import time
from pathlib import Path
from typing import Any

from src.utils import load_json, save_json


class Cookies:
    def __init__(self, home: Path) -> None:
        self.folder: Path = home / ".agent-setup" / "web"
        self.path: Path = self.folder / "cookies.json"
        self.profile: Path = self.folder / "profile"
        data = load_json(self.path)
        self.values: dict[str, str] = dict(data.get("cookies") or {})
        self.saved_at: float = float(data.get("saved_at") or 0)

    def has_login(self) -> bool:
        return bool(self.values.get("__Secure-1PSID"))

    def get_header(self) -> str:
        return "; ".join(f"{name}={value}" for name, value in self.values.items())

    def save(self, values: dict[str, str]) -> None:
        self.values = values
        self.saved_at = time.time()
        save_json(self.path, {"cookies": values, "saved_at": self.saved_at})

    def add(self, headers: list[str]) -> None:
        fresh: dict[str, str] = {}
        for header in headers:
            name, _, value = header.split(";", 1)[0].strip().partition("=")
            if name and value:
                fresh[name] = value
        if any(self.values.get(name) != value for name, value in fresh.items()):
            self.save({**self.values, **fresh})

    def clear(self) -> None:
        self.values = {}
        self.path.unlink(missing_ok=True)

    def get_age(self) -> float:
        return time.time() - self.saved_at if self.saved_at else -1

    @staticmethod
    def from_list(items: list[dict[str, Any]]) -> dict[str, str]:
        picked: dict[str, str] = {}
        for item in items:
            domain = str(item.get("domain") or "")
            if domain.endswith(("google.com", "gemini.google.com")) and item.get("value"):
                picked[str(item["name"])] = str(item["value"])
        return picked
