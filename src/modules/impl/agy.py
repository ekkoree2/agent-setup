import json
import os
import re
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from src.exceptions import SetupError
from src.models import Agent, Result, Status
from src.modules.base import Step
from src.utils import get_env, get_files, get_measure, get_short_path, load_files, load_json, load_text, run_command, save_bytes, save_json, set_env


class Agy(Step):
    title: str = "agy"

    def apply(self) -> Iterator[Result]:
        if not self.context.has(Agent.AGY):
            return
        folder = self.context.home / ".gemini"
        if not folder.is_dir():
            yield Result(Status.SKIP, "agy is not installed yet")
            return
        yield from self._migrate_old_plugin()
        yield from self._set_settings()
        yield self._set_status_line()
        yield from self._set_config()
        yield from self._set_env()
        yield self.drop_rules(folder / "GEMINI.md")
        yield self._add_optimizer()
        yield from self._hide_doctor()

    def _migrate_old_plugin(self) -> Iterator[Result]:
        old = self.context.home / ".gemini" / "config" / "plugins" / "claude-rules"
        manifest = old / "plugin.json"
        if not manifest.is_file() or "claude-setup" not in load_text(manifest):
            return
        if self.context.is_preview:
            yield Result(Status.SET, "old claude-rules plugin would be replaced by agent-rules")
            return
        for part in get_files(old):
            self.context.backup.save(old / part)
        shutil.rmtree(old)
        yield Result(Status.SET, "old claude-rules plugin replaced by agent-rules")

    def _set_settings(self) -> Iterator[Result]:
        wanted: dict[str, Any] = dict(self.context.load_wanted().get("agy", {}))
        picked_effort = self.context.pick.agy_effort
        if picked_effort:
            wanted["model"] = picked_effort.agy_model
        if not wanted:
            return
        path = self.context.home / ".gemini" / "antigravity-cli" / "settings.json"
        live = load_json(path)
        is_changed = False
        for key, value in wanted.items():
            is_picked = key == "model" and picked_effort is not None
            if key not in live:
                live[key] = value
                is_changed = True
                yield Result(Status.ADD, f"{key} = {json.dumps(value)}")
            elif live[key] == value:
                yield Result(Status.OK, f"{key} = {json.dumps(value)}")
            elif self.context.is_forced or is_picked:
                yield Result(Status.SET, f"{key}: {json.dumps(live[key])} -> {json.dumps(value)}")
                live[key] = value
                is_changed = True
            else:
                yield Result(Status.KEPT, f"{key} = {json.dumps(live[key])} (kit has {json.dumps(value)})")
        if is_changed and not self.context.is_preview:
            self.context.backup.save(path)
            save_json(path, live)

    def _set_status_line(self) -> Result:
        script = self.context.state / "hooks" / "tokens.py"
        command = f"{get_short_path(Path(sys.executable))} -B {get_short_path(self.context.state)}{os.sep}hooks{os.sep}tokens.py agy"
        if " " in command.replace(" -B ", "").removesuffix(" agy"):
            return Result(Status.SKIP, f"token line needs a path without spaces: {script}")
        path = self.context.home / ".gemini" / "antigravity-cli" / "settings.json"
        live = load_json(path)
        wanted: dict[str, str] = {"type": "command", "command": command}
        old = live.get("statusLine")
        if old == wanted:
            return Result(Status.OK, "status line shows the tokens of the chat")
        is_ours = isinstance(old, dict) and "tokens.py" in str(old.get("command") or "")
        if old and not is_ours and not self.context.is_forced:
            return Result(Status.KEPT, "you have your own status line")
        if not self.context.is_preview:
            live["statusLine"] = wanted
            self.context.backup.save(path)
            save_json(path, live)
        return Result(Status.SET if old else Status.ADD, "status line shows the tokens of the chat")

    def _merge_config(self, live: dict[str, Any], wanted: dict[str, Any], prefix: str) -> tuple[bool, list[Result]]:
        is_changed = False
        results: list[Result] = []
        for key, value in wanted.items():
            label = f"{prefix}.{key}" if prefix else key
            if isinstance(value, dict):
                child = live.get(key)
                if not isinstance(child, dict):
                    child = {}
                    live[key] = child
                    is_changed = True
                child_changed, child_results = self._merge_config(child, value, label)
                is_changed = is_changed or child_changed
                results.extend(child_results)
                continue
            if key not in live:
                live[key] = value
                is_changed = True
                results.append(Result(Status.ADD, f"config.{label} = {json.dumps(value)}"))
            elif live[key] == value:
                results.append(Result(Status.OK, f"config.{label} = {json.dumps(value)}"))
            else:
                results.append(Result(Status.SET, f"config.{label}: {json.dumps(live[key])} -> {json.dumps(value)}"))
                live[key] = value
                is_changed = True
        return is_changed, results

    def _set_config(self) -> Iterator[Result]:
        wanted: dict[str, Any] = dict(self.context.load_wanted().get("agy_config", {}))
        if not wanted:
            return
        path = self.context.home / ".gemini" / "config" / "config.json"
        live = load_json(path)
        is_changed, results = self._merge_config(live, wanted, "")
        yield from results
        if is_changed and not self.context.is_preview:
            self.context.backup.save(path)
            save_json(path, live)

    def _set_env(self) -> Iterator[Result]:
        wanted: dict[str, Any] = dict(self.context.load_wanted().get("agy_env", {}))
        for key, raw in wanted.items():
            value = str(raw)
            live = get_env(key)
            if live is None:
                set_env(key, value, self.context.is_preview)
                yield Result(Status.ADD, f"env.{key} = {json.dumps(value)}")
            elif live == value:
                yield Result(Status.OK, f"env.{key} = {json.dumps(value)}")
            elif self.context.is_forced or (key == "AGY_CLI_AUTO_COMPACT_OVERRIDE" and live == "120K" and value == "180K"):
                set_env(key, value, self.context.is_preview)
                yield Result(Status.SET, f"env.{key}: {json.dumps(live)} -> {json.dumps(value)}")
            else:
                yield Result(Status.KEPT, f"env.{key} = {json.dumps(live)} (kit has {json.dumps(value)})")

    def apply_pick(self) -> Iterator[Result]:
        if not self.context.has(Agent.AGY) or not self.context.pick.agy_effort:
            return
        folder = self.context.home / ".gemini"
        if not folder.is_dir():
            yield Result(Status.SKIP, "agy is not installed yet")
            return
        path = folder / "antigravity-cli" / "settings.json"
        live = load_json(path)
        value = self.context.pick.agy_effort.agy_model
        if live.get("model") == value:
            yield Result(Status.OK, f"model = {json.dumps(value)}")
            return
        if "model" not in live:
            yield Result(Status.ADD, f"model = {json.dumps(value)}")
        else:
            yield Result(Status.SET, f"model: {json.dumps(live['model'])} -> {json.dumps(value)}")
        if not self.context.is_preview:
            live["model"] = value
            self.context.backup.save(path)
            save_json(path, live)

    def _find_measure(self) -> list[str] | None:
        candidates = [
            self.context.claude / "plugins" / "marketplaces" / "alexgreensh-token-optimizer" / "plugins" / "token-optimizer",
        ]
        codex_cache = self.context.home / ".codex" / "plugins" / "cache" / "alexgreensh-token-optimizer" / "token-optimizer"
        versions = [path for path in codex_cache.glob("*") if re.fullmatch(r"\d+\.\d+\.\d+", path.name)]
        latest = max(versions, key=lambda path: [int(part) for part in path.name.split(".")], default=None)
        if latest:
            candidates.append(latest)
        repo = self.context.state / "cache" / "token-optimizer"
        candidates.extend([repo / "plugins" / "token-optimizer", repo])
        for root in candidates:
            measure = get_measure(root)
            if Path(measure[-1]).is_file():
                return measure
        return None

    def _trim_optimizer_hooks(self, plugin: Path) -> bool:
        path = plugin / "hooks.json"
        if not path.is_file():
            return False
        data = load_json(path)
        section = data.get("token-optimizer")
        if not isinstance(section, dict) or "PreInvocation" not in section:
            return False
        del section["PreInvocation"]
        save_json(path, data)
        return True

    def _hide_doctor(self) -> Iterator[Result]:
        locator = load_text(self.context.home / ".gemini" / "config" / "plugins" / "token-optimizer" / "measure-path").strip()
        path = Path(locator).with_name("antigravity_doctor.py") if locator else None
        if path is None or not path.is_file():
            return
        try:
            text = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return
        if "CREATE_NO_WINDOW" in text:
            yield Result(Status.OK, "token optimizer agy checks run hidden")
            return
        flag = 'creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),'
        pattern = r"(subprocess\.(?:run|Popen)\((\r?\n)([ \t]+)\[[^\]\r\n]*\],\r?\n)"
        new = re.sub(pattern, lambda match: f"{match.group(1)}{match.group(3)}{flag}{match.group(2)}", text)
        if new == text:
            return
        if self.context.is_preview:
            yield Result(Status.SET, "token optimizer agy checks would run hidden, no more popup windows after each turn")
            return
        self.context.backup.save(path)
        save_bytes(path, new.encode("utf-8"))
        yield Result(Status.SET, "token optimizer agy checks run hidden, no more popup windows after each turn")

    def _add_optimizer(self) -> Result:
        plugin = self.context.home / ".gemini" / "config" / "plugins" / "token-optimizer"
        if self.context.is_preview:
            hooks = plugin / "hooks.json"
            if hooks.is_file():
                section = load_json(hooks).get("token-optimizer", {})
                if isinstance(section, dict) and "PreInvocation" in section:
                    return Result(Status.SET, "token optimizer pre-invocation hook would be trimmed")
                return Result(Status.OK, "token optimizer runs every session")
            return Result(Status.ADD, "token optimizer would be installed")
        measure = self._find_measure()
        if measure is None:
            git = shutil.which("git")
            if not git:
                raise SetupError("git is missing, check the tools part above")
            repo = self.context.state / "cache" / "token-optimizer"
            if repo.exists():
                shutil.rmtree(repo)
            repo.parent.mkdir(parents=True, exist_ok=True)
            run_command([git, "clone", "--depth", "1", "https://github.com/alexgreensh/token-optimizer.git", str(repo)], 180)
            measure = self._find_measure()
        if measure is None:
            return Result(Status.FAIL, "token optimizer files are missing")
        old = load_files([plugin / part for part in get_files(plugin)]) if plugin.is_dir() else {}
        run_command([*measure, "--runtime", "antigravity", "antigravity-install"], 180)
        self._trim_optimizer_hooks(plugin)
        new = load_files([plugin / part for part in get_files(plugin)]) if plugin.is_dir() else {}
        if new == old:
            return Result(Status.OK, "token optimizer runs every session")
        return Result(Status.SET if old else Status.ADD, "token optimizer installed")
