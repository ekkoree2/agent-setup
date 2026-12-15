import getpass
import os
from pathlib import Path

from src.exceptions import UnusedError
from src.models import Gateway
from src.utils import load_json, load_text, save_text


def load_key(home: Path, gateway: Gateway, url: str, can_ask: bool) -> str:
    saved = home / ".agent-setup" / gateway.key_file
    key = os.environ.get(gateway.env_key, "").strip() or load_text(saved).strip()
    if key:
        return key
    if gateway.has_legacy:
        old: dict[str, str] = load_json(home / ".claude" / "settings_unused.json").get("env", {})
        if old.get("ANTHROPIC_BASE_URL", "").rstrip("/") == url:
            key = old.get("ANTHROPIC_AUTH_TOKEN", "").strip()
        if key:
            return key
    if not can_ask:
        raise UnusedError(f"no api key, set {gateway.env_key}")
    key = getpass.getpass(f"{gateway.title} api key (saved on this pc, enter to skip): ").strip()
    if not key:
        raise UnusedError("no api key")
    save_text(saved, key)
    return key
