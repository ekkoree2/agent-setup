import copy
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from src.models import Agent, Api, Result, Status
from src.modules.base import Step
from src.storage.toml import Toml
from src.switches.impl.agy import AgySwitch
from src.switches.impl.claude import ClaudeSwitch
from src.switches.impl.codex import CodexSwitch
from src.utils import drop_keys, load_json, load_text, save_json


class Settings(Step):
    title: str = "claude settings"

    def apply(self) -> Iterator[Result]:
        if not self.context.has(Agent.CLAUDE):
            return
        path = self.context.settings
        live = ClaudeSwitch(self.context).get_own(load_json(path))
        old = copy.deepcopy(live)
        wanted = self.context.load_wanted()
        picked = self.context.pick.to_settings()
        yield from self._merge(live, wanted["force"], True, "")
        yield from self._merge(live, picked, True, "")
        yield from self._merge(live, drop_keys(wanted["fill"], picked), False, "")
        yield from self._drop(live, wanted.get("drop", {}))
        yield from self._sync_advisor(live)
        yield from self._add_mods(live)
        if live != old and not self.context.is_preview:
            self.context.backup.save(path)
            save_json(path, live)

    def apply_pick(self) -> Iterator[Result]:
        if not self.context.has(Agent.CLAUDE):
            return
        picked = self.context.pick.to_settings()
        if not picked:
            return
        path = self.context.settings
        live = ClaudeSwitch(self.context).get_own(load_json(path))
        old = copy.deepcopy(live)
        yield from self._merge(live, picked, True, "")
        if "advisorModel" in picked:
            yield from self._sync_advisor(live)
        if live != old and not self.context.is_preview:
            self.context.backup.save(path)
            save_json(path, live)

    def save(self) -> Iterator[Result]:
        wanted = self.context.load_wanted()
        if self.context.has(Agent.CLAUDE):
            live = ClaudeSwitch(self.context).get_own(load_json(self.context.settings))
            self._refresh(wanted["force"], live)
            self._refresh(wanted["fill"], live)
        if self.context.has(Agent.CODEX):
            switch = CodexSwitch(self.context)
            config = Toml(switch.get_own(load_text(switch.config)))
            for section in ("codex", "codex_fill"):
                for table, values in wanted.get(section, {}).items():
                    for key in values:
                        values[key] = config.get(table, key) or values[key]
        if self.context.has(Agent.AGY) and "agy" in wanted:
            agy = load_json(self.context.home / ".gemini" / "antigravity-cli" / "settings.json")
            switch = AgySwitch(self.context)
            gateway_models = {
                label
                for api in Api.get_remotes()
                for label in switch.load_gateway(api, allow_empty=True, cache_only=True).get("models", {}).values()
            }
            prefixes = tuple(api.prefix for api in Api.get_remotes())
            current = str(agy.get("model") or "")
            if current in gateway_models or current.startswith(prefixes):
                del agy["model"]
            self._refresh(wanted["agy"], agy)
        save_json(self.context.wanted, wanted)
        yield Result(Status.SET, "kit settings saved")

    def _merge(self, live: dict[str, Any], wanted: dict[str, Any], is_forced: bool, prefix: str) -> Iterator[Result]:
        for key, value in wanted.items():
            name = f"{prefix}{key}"
            if isinstance(value, dict) and isinstance(live.get(key, {}), dict):
                yield from self._merge(live.setdefault(key, {}), value, is_forced, f"{name}.")
            elif key not in live:
                live[key] = value
                yield Result(Status.ADD, f"{name} = {json.dumps(value)}")
            elif live[key] == value:
                yield Result(Status.OK, f"{name} = {json.dumps(value)}")
            elif is_forced or self.context.is_forced:
                yield Result(Status.SET, f"{name}: {json.dumps(live[key])} -> {json.dumps(value)}")
                live[key] = value
            else:
                yield Result(Status.KEPT, f"{name} = {json.dumps(live[key])} (kit has {json.dumps(value)})")

    def _drop(self, live: dict[str, Any], wanted: dict[str, list[str]]) -> Iterator[Result]:
        for table, keys in wanted.items():
            part = live.get(table)
            if not isinstance(part, dict):
                continue
            for key in keys:
                if key in part:
                    del part[key]
                    yield Result(Status.SET, f"{table}.{key} removed")

    def _refresh(self, wanted: dict[str, Any], live: dict[str, Any]) -> None:
        for key, value in wanted.items():
            if isinstance(value, dict) and isinstance(live.get(key), dict):
                self._refresh(value, live[key])
            elif key in live:
                wanted[key] = live[key]

    def _sync_advisor(self, live: dict[str, Any]) -> Iterator[Result]:
        env: dict[str, str] = live.setdefault("env", {})
        value = "" if live.get("advisorModel") else "1"
        yield from self._merge(env, {"CLAUDE_CODE_DISABLE_ADVISOR_TOOL": value}, True, "env.")

    def _add_mods(self, live: dict[str, Any]) -> Iterator[Result]:
        stored = self.context.kit / "claude" / "mods"
        mods_root = self.context.claude / "mods"
        env: dict[str, str] = live.setdefault("env", {})
        folders = [entry for entry in env.get("CLAUDE_CODE_PLUGIN_DIRS", "").split(os.pathsep) if entry]
        kept: list[str] = []
        for entry in folders:
            path = Path(entry).expanduser()
            if path.parent == mods_root and not path.exists():
                yield Result(Status.SET, f"stale mod {path.name} removed")
                continue
            kept.append(entry)
        if len(kept) != len(folders):
            env["CLAUDE_CODE_PLUGIN_DIRS"] = os.pathsep.join(kept)
            folders = kept
        for manifest in sorted(stored.glob("*/.claude-plugin/plugin.json")):
            folder = mods_root / manifest.parents[1].name
            if any(Path(entry).expanduser() == folder for entry in folders):
                yield Result(Status.OK, f"mod {folder.name} loads every session")
                continue
            folders.append(folder.as_posix())
            env["CLAUDE_CODE_PLUGIN_DIRS"] = os.pathsep.join(folders)
            yield Result(Status.ADD, f"mod {folder.name} loads every session")
