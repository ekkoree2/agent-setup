import getpass
from pathlib import Path

from src.exceptions import UnusedError
from src.models import Gateway
from src.network.catalog import find_key
from src.utils import save_text


def load_key(home: Path, gateway: Gateway, url: str, can_ask: bool) -> str:
    key, _ = find_key(home, gateway.key_file, gateway.env_key, gateway.has_legacy, url)
    if key:
        return key
    if not can_ask:
        raise UnusedError(f"no api key, set {gateway.env_key}")
    key = getpass.getpass(f"{gateway.title} api key (saved on this pc, enter to skip): ").strip()
    if not key:
        raise UnusedError("no api key")
    save_text(home / ".agent-setup" / gateway.key_file, key)
    return key
