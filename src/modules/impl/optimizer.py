from collections.abc import Iterator
from pathlib import Path

from src.models import Agent, Result, Status
from src.modules.base import Step
from src.utils import get_measure, load_json, load_output, load_text, run_command


class Optimizer(Step):
    title: str = "claude optimizer"

    def apply(self) -> Iterator[Result]:
        if not self.context.has(Agent.CLAUDE):
            return
        installed = load_json(self.context.claude / "plugins" / "installed_plugins.json")
        entries = installed.get("plugins", {}).get("token-optimizer@alexgreensh-token-optimizer")
        if not entries:
            yield Result(Status.SKIP, "token optimizer is not installed yet")
            return
        measure = [*get_measure(Path(entries[0]["installPath"])), "--runtime", "claude"]
        yield from self.enable_features(measure)
        yield from self._clean_hooks(measure)
        yield from self._add_status_line(measure)
        yield from self.drop_routing(measure, self.context.claude / "CLAUDE.md")

    def enable_features(self, measure: list[str]) -> Iterator[Result]:
        running = 0
        for name, feature in load_output([*measure, "v5", "status", "--json"]).items():
            if not feature["recommended"] or feature.get("managed_by_hooks"):
                continue
            if feature["enabled"]:
                running += 1
            elif feature["source"] not in ("default", "codex opt-in") and not self.context.is_forced:
                yield Result(Status.KEPT, f"{name} was switched off by you")
            elif self.context.is_preview:
                yield Result(Status.ADD, f"{name} would be switched on")
            else:
                run_command([*measure, "v5", "enable", name])
                yield Result(Status.ADD, f"{name} switched on")
        yield Result(Status.OK, f"{running} savings features already on")

    def _clean_hooks(self, measure: list[str]) -> Iterator[Result]:
        command = [*measure, "cleanup-duplicate-hooks", "--json"]
        amount: int = load_output([*command, "--dry-run"]).get("removed", 0)
        if not amount:
            yield Result(Status.OK, "no double hooks")
            return
        if not self.context.is_preview:
            self.context.backup.save(self.context.settings)
            run_command(command)
        yield Result(Status.SET, f"{amount} double hooks removed")

    def _add_status_line(self, measure: list[str]) -> Iterator[Result]:
        if "statusLine" in load_json(self.context.settings):
            yield Result(Status.OK, "status line set")
            return
        if self.context.is_preview:
            yield Result(Status.ADD, "status line would be set")
            return
        self.context.backup.save(self.context.settings)
        run_command([*measure, "setup-quality-bar"])
        if "statusLine" not in load_json(self.context.settings):
            yield Result(Status.FAIL, "status line was not set")
            return
        yield Result(Status.ADD, "status line set")

    def drop_routing(self, measure: list[str], rules: Path) -> Iterator[Result]:
        if "TOKEN_OPTIMIZER:MODEL_ROUTING" not in load_text(rules):
            yield Result(Status.OK, f"no routing rules in {rules.name}")
            return
        if self.context.is_preview:
            yield Result(Status.SET, f"routing rules would be removed from {rules.name}")
            return
        self.context.backup.save(rules)
        run_command([*measure, "inject-routing", "--uninstall"])
        yield Result(Status.SET, f"routing rules removed from {rules.name}, tools pick models now")
