import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from kit.shared.unused.src.network.catalog import find_key, load_gateway_config
from src.models import Agent, Api, Context, State
from src.modules.impl.unused import get_switches
from src.storage.backup import Backup
from src.storage.toml import Toml
from src.switches.impl.claude import ClaudeSwitch
from src.switches.impl.codex import CodexSwitch
from src.utils import load_text, peek_json, save_bytes


def get_key_state(home: Path, api: Api, url: str = "") -> str:
    _, source = find_key(home, api.key_file, api.env_key, api is Api.UNUSED, url or api.get_url())
    return source


def save_gateway_key(home: Path, api: Api, key: str) -> None:
    path = home / ".agent-setup" / api.key_file
    save_bytes(path, f"{key.strip()}\n".encode("utf-8"))


def clear_gateway_key(home: Path, api: Api) -> bool:
    path = home / ".agent-setup" / api.key_file
    if not path.is_file():
        return False
    path.unlink()
    return True


def load_gateway_state(home: Path, kit: Path, api: Api, max_age: float = 0) -> dict[str, Any]:
    if api.config:
        return peek_json(kit / "shared" / "unused" / api.config)
    url = api.get_url()
    key, _ = find_key(home, api.key_file, api.env_key, api is Api.UNUSED, url)
    return load_gateway_config(
        home,
        api.key,
        url,
        key,
        api.context,
        api.output,
        max_age=max_age,
        timeout=5,
        allow_empty=True,
    )


def load_state(home: Path, kit: Path) -> State:
    look = Context(home, kit, Backup(home), tuple(Agent), True, False)
    wanted = peek_json(look.wanted)
    live = ClaudeSwitch(look).get_own(peek_json(look.settings))
    codex_switch = CodexSwitch(look)
    codex_live = (Toml(codex_switch.get_own(load_text(codex_switch.config))).get("", "model_reasoning_effort") or "").strip('"')
    codex_kit = str(wanted.get("codex_fill", {}).get("", {}).get("model_reasoning_effort", "")).strip('"')
    remotes = Api.get_remotes()
    with ThreadPoolExecutor(max_workers=len(remotes)) as pool:
        futures = {api: pool.submit(load_gateway_state, home, kit, api) for api in remotes}
        gateways: dict[Api, dict[str, Any]] = {api: future.result() for api, future in futures.items()}
    agy_live = str(peek_json(home / ".gemini" / "antigravity-cli" / "settings.json").get("model") or "")
    prefixes = tuple(api.prefix for api in remotes)
    if agy_live.startswith(prefixes):
        agy_live = ""
    else:
        for gateway in gateways.values():
            gateway_models = gateway.get("models", {})
            if isinstance(gateway_models, dict) and agy_live in gateway_models.values():
                agy_live = ""
                break
    agy_kit = str(wanted.get("agy", {}).get("model") or "")
    apis = {switch.agent: switch.get_api() for switch in get_switches(look)}
    installed = {agent: shutil.which(agent.key) is not None for agent in Agent}
    key_states = {api: get_key_state(home, api, api.get_url()) for api in Api.get_gateways()}
    has_setup = (home / ".agent-setup" / "setup.json").is_file()
    return State(
        home=home,
        kit_dir=kit,
        live=live,
        kit=wanted.get("fill", {}),
        apis=apis,
        installed=installed,
        codex=(codex_live, codex_kit),
        agy=(agy_live, agy_kit),
        gateways=gateways,
        key_states=key_states,
        has_setup=has_setup,
    )
