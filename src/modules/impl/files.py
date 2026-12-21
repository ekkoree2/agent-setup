import shutil
from collections.abc import Iterator
from enum import Enum

from src.models import Agent, Result, Status
from src.modules.base import Step
from src.utils import from_kit, get_files, save_bytes, to_kit


class Item(Enum):
    CLAUDE_ADVISOR = (".claude/agents/advisor.md", "claude/agents/advisor.md", "", (Agent.CLAUDE,), True, True)
    CLAUDE_MODS = (".claude/mods", "claude/mods", "", (Agent.CLAUDE,), True, True)
    FRESH_START = (".agent-setup/hooks/fresh_start.py", "shared/fresh_start.py", "", (Agent.CODEX, Agent.AGY), True, True)
    KARPATHY = (".agent-setup/hooks/karpathy.txt", "shared/karpathy.txt", "", (Agent.CLAUDE, Agent.CODEX, Agent.AGY), True, True)
    KEYS = (".agent-setup/hooks/keys.py", "shared/keys.py", "", (Agent.CLAUDE, Agent.CODEX, Agent.AGY), True, True)
    GUI = (".agent-setup/hooks/gui.py", "shared/gui.py", "", (Agent.CLAUDE, Agent.CODEX, Agent.AGY), True, True)
    BUDGET = (".agent-setup/hooks/budget.py", "shared/budget.py", "", (Agent.CLAUDE, Agent.CODEX, Agent.AGY), True, True)
    CHECKS = (".agent-setup/hooks/checks.py", "shared/checks.py", "", (Agent.CLAUDE, Agent.CODEX, Agent.AGY), True, True)
    TOKENS = (".agent-setup/hooks/tokens.py", "shared/tokens.py", "", (Agent.CLAUDE, Agent.CODEX, Agent.AGY), True, True)
    RECALL = (".agent-setup/hooks/recall.py", "shared/recall.py", "", (Agent.CLAUDE, Agent.CODEX, Agent.AGY), True, True)
    CONTEXT = (".agent-setup/hooks/claude_context.py", "shared/claude_context.py", "", (Agent.CLAUDE, Agent.CODEX, Agent.AGY), True, True)
    CONTEXT_DATA = (".agent-setup/hooks/context_data.py", "shared/context_data.py", "", (Agent.CLAUDE, Agent.CODEX, Agent.AGY), True, True)
    CODEX_AGENTS = (".codex/agents", "codex/agents", ".codex", (Agent.CODEX,), True, True)
    CODEX_SKILLS = (".codex/skills", "codex/skills", ".codex", (Agent.CODEX,), True, True)
    AGY_PLUGIN = (".gemini/config/plugins/agent-rules", "agy/agent-rules", ".gemini", (Agent.AGY,), True, True)
    AGY_SKILLS = (".gemini/config/skills", "agy/skills", ".gemini", (Agent.AGY,), True, True)
    UNUSED = (".agent-setup/unused", "shared/unused", "", (Agent.CLAUDE, Agent.CODEX, Agent.AGY), True, False)

    def __init__(
        self,
        live: str,
        stored: str,
        needs: str,
        agents: tuple[Agent, ...],
        is_owned: bool,
        is_saved: bool,
    ) -> None:
        self.live: str = live
        self.stored: str = stored
        self.needs: str = needs
        self.agents: tuple[Agent, ...] = agents
        self.is_owned: bool = is_owned
        self.is_saved: bool = is_saved


class Gone(Enum):
    AGY_RULES = (".gemini/config/plugins/agent-rules/rules", (Agent.AGY,), "hooks do this now")
    AGY_EFFORT_FIT = (".gemini/config/plugins/agent-rules/effort_fit.py", (Agent.AGY,), "effort-fit was removed")
    AGY_EFFORT_FIT_JUDGE = (".gemini/config/plugins/agent-rules/agents/effort-fit-judge.md", (Agent.AGY,), "effort-fit was removed")
    CODEX_CONTEXT = (".codex/claude_context.py", (Agent.CODEX,), "hooks do this now")
    CLAUDE_RULES = (".claude/CLAUDE.md", (Agent.CLAUDE,), "the context hook injects it now")
    CLAUDE_EFFORT_FIT = (".claude/mods/effort-fit", (Agent.CLAUDE,), "effort-fit was removed")
    MEMORY = (".claude/projects/*-agent-setup/memory", (Agent.CLAUDE,), "the context hook injects it now")

    def __init__(self, live: str, agents: tuple[Agent, ...], note: str) -> None:
        self.live: str = live
        self.agents: tuple[Agent, ...] = agents
        self.note: str = note


class Files(Step):
    title: str = "files"

    def apply(self) -> Iterator[Result]:
        yield from self._drop_gone()
        home = self.context.home
        for item in Item:
            if not any(self.context.has(agent) for agent in item.agents):
                continue
            source = self.context.kit / item.stored
            if item.needs and not (home / item.needs).is_dir():
                continue
            if not source.exists():
                yield Result(Status.SKIP, f"{item.live} is not in the kit")
                continue
            same = 0
            for part in get_files(source):
                target = home / item.live / part
                name = target.relative_to(home).as_posix()
                data = from_kit((source / part).read_bytes(), home)
                if not target.is_file():
                    status = Status.ADD
                elif target.read_bytes() == data:
                    same += 1
                    continue
                elif item.is_owned or self.context.is_forced:
                    status = Status.SET
                else:
                    yield Result(Status.KEPT, f"{name} differs from the kit")
                    continue
                if not self.context.is_preview:
                    self.context.backup.save(target)
                    save_bytes(target, data)
                yield Result(status, name)
            if same:
                yield Result(Status.OK, f"{item.live} ({same} same)")

    def _drop_gone(self) -> Iterator[Result]:
        for old in Gone:
            if not any(self.context.has(agent) for agent in old.agents):
                continue
            home = self.context.home
            if any(mark in old.live for mark in "*?"):
                targets = sorted(home.glob(old.live))
            else:
                targets = [home / old.live] if (home / old.live).exists() else []
            for target in targets:
                name = target.relative_to(home).as_posix()
                if self.context.is_preview:
                    yield Result(Status.SET, f"{name} would be removed, {old.note}")
                    continue
                for part in get_files(target):
                    self.context.backup.save(target / part)
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
                yield Result(Status.SET, f"{name} removed, {old.note}")

    def save(self) -> Iterator[Result]:
        home = self.context.home
        for item in Item:
            if not item.is_saved or not any(self.context.has(agent) for agent in item.agents):
                continue
            source = home / item.live
            target = self.context.kit / item.stored
            if not source.exists():
                yield Result(Status.SKIP, f"{item.live} not found, kit left as is")
                continue
            if target.is_dir():
                shutil.rmtree(target)
            parts = get_files(source)
            for part in parts:
                save_bytes(target / part, to_kit((source / part).read_bytes(), home))
            yield Result(Status.SET, f"{item.live} ({len(parts)} saved)")
