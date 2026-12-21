import re
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from src.exceptions import SetupError
from src.models import Agent, Result, Status
from src.modules.base import Step
from src.modules.impl.optimizer import Optimizer
from src.storage.toml import Toml
from src.switches.impl.codex import CodexSwitch
from src.utils import get_measure, load_files, load_json, load_text, run_command, save_bytes, save_json


class Codex(Step):
    title: str = "codex"

    def apply(self) -> Iterator[Result]:
        if not self.context.has(Agent.CODEX):
            return
        folder = self.context.home / ".codex"
        if not folder.is_dir():
            yield Result(Status.SKIP, "codex is not installed yet")
            return
        yield from self._add_optimizer()
        yield from self._set_config()
        if CodexSwitch(self.context).add_commands():
            yield Result(Status.SET, "/unused and /exp added to the codex command list")
        yield from self._empty_rules()
        yield self.drop_rules(folder / "AGENTS.md")
        hooks = self.context.state / "hooks"
        yield from self._add_hook(hooks / "claude_context.py", "codex", "claude context", 15, "SessionStart")
        guard = hooks / "fresh_start.py"
        yield from self._add_hook(guard, "codex", "fresh-start guard", 25, "UserPromptSubmit")
        yield from self._add_hook(CodexSwitch(self.context).tool, "chat codex", "unused switch", 60, "UserPromptSubmit")
        yield from self._add_hook(CodexSwitch(self.context).tool, "chat codex", "unused switch on close", 3, "SessionEnd")
        yield from self._add_hook(hooks / "checks.py", "codex", "check-work", 30, "Stop")

    def _set_config(self) -> Iterator[Result]:
        path = self.context.home / ".codex" / "config.toml"
        config = Toml(load_text(path))
        wanted = self.context.load_wanted()
        is_changed = False
        is_changed |= yield from self._merge_toml(config, wanted["codex"], True)
        fill: dict[str, dict[str, str]] = {
            table: dict(values) for table, values in wanted.get("codex_fill", {}).items()
        }
        picked_effort = self.context.pick.codex_effort
        if picked_effort:
            fill.setdefault("", {})["model_reasoning_effort"] = f'"{picked_effort.value}"'
        is_changed |= yield from self._merge_toml(config, fill, bool(picked_effort))
        for table, keys in wanted.get("codex_drop", {}).items():
            for key in keys:
                if config.get(table, key) is None:
                    continue
                config.drop(table, key)
                config.drop_empty(table)
                is_changed = True
                yield Result(Status.SET, f"{table}.{key} removed")
        if is_changed and not self.context.is_preview:
            self.context.backup.save(path)
            save_bytes(path, config.get_text().encode("utf-8"))

    def apply_pick(self) -> Iterator[Result]:
        if not self.context.has(Agent.CODEX) or not self.context.pick.codex_effort:
            return
        folder = self.context.home / ".codex"
        if not folder.is_dir():
            yield Result(Status.SKIP, "codex is not installed yet")
            return
        path = folder / "config.toml"
        config = Toml(load_text(path))
        wanted = {"": {"model_reasoning_effort": f'"{self.context.pick.codex_effort.value}"'}}
        is_changed = yield from self._merge_toml(config, wanted, True)
        if is_changed and not self.context.is_preview:
            self.context.backup.save(path)
            save_bytes(path, config.get_text().encode("utf-8"))

    def _merge_toml(self, config: Toml, wanted: dict[str, dict[str, str]], is_forced: bool) -> Iterator[Result]:
        is_changed = False
        for table, values in wanted.items():
            for key, value in values.items():
                name = f"{table}.{key}" if table else key
                old = config.get(table, key)
                if old == value:
                    yield Result(Status.OK, f"{name} = {value}")
                    continue
                if old is not None and not is_forced and not self.context.is_forced:
                    yield Result(Status.KEPT, f"{name} = {old} (kit has {value})")
                    continue
                try:
                    config.set(table, key, value)
                except SetupError as error:
                    yield Result(Status.FAIL, str(error))
                    continue
                is_changed = True
                if old is None:
                    yield Result(Status.ADD, f"{name} = {value}")
                else:
                    yield Result(Status.SET, f"{name}: {old} -> {value}")
        return is_changed

    def _empty_rules(self) -> Iterator[Result]:
        path = self.context.home / ".codex" / "rules" / "default.rules"
        lines = len(load_text(path).strip().splitlines())
        if not lines:
            yield Result(Status.OK, "default.rules is empty")
            return
        if not self.context.is_preview:
            self.context.backup.save(path)
            save_bytes(path, b"")
        yield Result(Status.SET, f"default.rules emptied ({lines} saved approvals, copy in backups)")

    def _add_optimizer(self) -> Iterator[Result]:
        root = self._find_optimizer()
        if root:
            yield Result(Status.OK, f"token optimizer {root.name}")
        elif self.context.is_preview:
            yield Result(Status.ADD, "token optimizer and its hooks would be installed")
            return
        else:
            root = self._install_optimizer()
            yield Result(Status.ADD, f"token optimizer {root.name} installed")
        yield from self._set_hooks(root)
        yield from self._fix_launcher(root)
        measure = [*get_measure(root), "--runtime", "codex"]
        yield from Optimizer(self.context).enable_features(measure)
        yield from Optimizer(self.context).drop_routing(measure, self.context.home / ".codex" / "AGENTS.md")

    def _fix_launcher(self, root: Path) -> Iterator[Result]:
        source = root / "hooks" / "windows-launcher.py"
        target = root.parent / source.name
        if not source.is_file():
            return
        data = source.read_bytes()
        if target.is_file() and target.read_bytes() == data:
            yield Result(Status.OK, "token optimizer launcher is in place")
            return
        if self.context.is_preview:
            yield Result(Status.ADD, "token optimizer launcher would be restored")
            return
        save_bytes(target, data)
        yield Result(Status.SET, "token optimizer launcher restored")

    def _find_optimizer(self) -> Path | None:
        folder = self.context.home / ".codex"
        config = Toml(load_text(folder / "config.toml"))
        if config.get('plugins."token-optimizer@alexgreensh-token-optimizer"', "enabled") != "true":
            return None
        cache = folder / "plugins" / "cache" / "alexgreensh-token-optimizer" / "token-optimizer"
        versions = [path for path in cache.glob("*") if re.fullmatch(r"\d+\.\d+\.\d+", path.name)]
        return max(versions, key=lambda path: [int(part) for part in path.name.split(".")], default=None)

    def _install_optimizer(self) -> Path:
        codex = shutil.which("codex")
        if not codex or not shutil.which("git"):
            raise SetupError("codex or git is missing, check the tools part above")
        path = self.context.home / ".codex" / "config.toml"
        config = Toml(load_text(path))
        self.context.backup.save(path)
        if config.get("marketplaces.alexgreensh-token-optimizer", "source") is None:
            run_command([codex, "plugin", "marketplace", "add", "alexgreensh/token-optimizer"], 180)
        run_command([codex, "plugin", "add", "token-optimizer@alexgreensh-token-optimizer"], 180)
        root = self._find_optimizer()
        if not root:
            raise SetupError("codex did not install token optimizer")
        return root

    def _set_hooks(self, root: Path) -> Iterator[Result]:
        folder = self.context.home / ".codex"
        hooks = folder / "hooks.json"
        config = folder / "config.toml"
        if self.context.is_preview:
            hook_text = load_text(hooks)
            is_ready = (
                "token-optimizer/scripts/windows-launcher" in hook_text
                and "codex_command_compress.py" in hook_text
                and "token-optimizer status line" in load_text(config)
            )
            if is_ready:
                yield Result(Status.OK, "token optimizer runs every session")
            else:
                yield Result(Status.ADD, "token optimizer hooks, bash compression and status line would be set")
            return
        paths = [hooks, config]
        old = load_files(paths)
        run_command(
            [*get_measure(root), "--runtime", "codex", "codex-install", "--enable-bash-compression", "--enable-status-line"],
            180,
        )
        new = load_files(paths)
        if new == old:
            yield Result(Status.OK, "token optimizer runs every session")
            return
        for path, data in old.items():
            if new[path] != data:
                self.context.backup.store(path, data)
        yield Result(Status.SET, "token optimizer hooks, bash compression and status line set")
        if new.get(hooks) != old.get(hooks):
            yield Result(Status.TODO, "start codex in a terminal once and approve the token optimizer hooks if it asks, apps can't ask")

    def _add_hook(self, script: Path, arguments: str, label: str, limit: int, event: str) -> Iterator[Result]:
        if not script.is_file() and not self.context.is_preview:
            yield Result(Status.SKIP, f"{label} script missing")
            return
        path = self.context.home / ".codex" / "hooks.json"
        live: dict[str, Any] = load_json(path)
        groups: list[dict[str, Any]] = live.setdefault("hooks", {}).setdefault(event, [])
        python = f'"{sys.executable}"' if " " in sys.executable else sys.executable
        desired = f'{python} -B "{script}" {arguments}'
        found = [
            hook
            for group in groups
            for hook in group.get("hooks", [])
            if f'{script.name}" {arguments}' in hook.get("command", "")
        ]
        if any(hook.get("command") == desired and hook.get("timeout") == limit for hook in found):
            yield Result(Status.OK, f"{label} hook is set")
            return
        if found:
            if self.context.is_preview:
                yield Result(Status.SET, f"{label} would be updated")
                return
            self.context.backup.save(path)
            for hook in found:
                hook["command"] = desired
                hook["timeout"] = limit
            save_json(path, live)
            yield Result(Status.SET, f"{label} updated")
            yield Result(Status.TODO, f"start codex in a terminal once and approve the {label} hook if it asks, apps can't ask")
            return
        if self.context.is_preview:
            yield Result(Status.ADD, f"{label} would be added")
            return
        self.context.backup.save(path)
        hook = {"type": "command", "command": desired, "timeout": limit}
        groups.append({"hooks": [hook]})
        save_json(path, live)
        yield Result(Status.ADD, f"{label} added")
        yield Result(Status.TODO, f"start codex in a terminal once and approve the {label} hook if it asks, apps can't ask")
