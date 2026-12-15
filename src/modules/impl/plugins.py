import shutil
from collections.abc import Iterator
from typing import Any

from src.exceptions import SetupError
from src.models import Agent, Result, Status
from src.modules.base import Step
from src.utils import load_output, run_command


class Plugins(Step):
    title: str = "claude plugins"

    def apply(self) -> Iterator[Result]:
        if not self.context.has(Agent.CLAUDE):
            return
        wanted: dict[str, str] = self.context.load_wanted()["plugins"]
        claude = shutil.which("claude")
        if not claude:
            if not self.context.is_preview:
                raise SetupError("claude is missing, check the tools part above")
            for plugin in wanted:
                yield Result(Status.ADD, f"{plugin} would be installed")
            return
        markets = {market["name"] for market in load_output([claude, "plugin", "marketplace", "list", "--json"])}
        installed: dict[str, dict[str, Any]] = {
            plugin["id"]: plugin for plugin in load_output([claude, "plugin", "list", "--json"])
        }
        for plugin, source in wanted.items():
            state = installed.get(plugin)
            if state and state["enabled"]:
                yield Result(Status.OK, f"{plugin} {state['version']}")
                continue
            if self.context.is_preview:
                yield Result(Status.ADD, f"{plugin} would be {'enabled' if state else 'installed'}")
                continue
            self.context.backup.save(self.context.settings)
            try:
                if state:
                    run_command([claude, "plugin", "enable", plugin])
                    yield Result(Status.SET, f"{plugin} enabled")
                    continue
                market = plugin.split("@")[-1]
                if market not in markets:
                    run_command([claude, "plugin", "marketplace", "add", source])
                    markets.add(market)
                run_command([claude, "plugin", "install", plugin])
                yield Result(Status.ADD, f"{plugin} installed")
            except SetupError as error:
                yield Result(Status.FAIL, f"{plugin}: {error}")
