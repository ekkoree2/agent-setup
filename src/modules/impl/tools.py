import os
import shutil
import winreg
from collections.abc import Iterator
from enum import Enum

from src.exceptions import SetupError
from src.models import Agent, Result, Status
from src.modules.base import Step
from src.utils import add_path, run_command


class Tool(Enum):
    GIT = ("git", "Git.Git", "https://git-scm.com/download/win", "", "", (Agent.CLAUDE, Agent.CODEX, Agent.AGY))
    NODE = ("node", "OpenJS.NodeJS.LTS", "https://nodejs.org", "", "", (Agent.CLAUDE,))
    CLAUDE = ("claude", "", "https://claude.ai/install.ps1", ".local/bin", ".claude", (Agent.CLAUDE,))
    CODEX = (
        "codex",
        "",
        "https://chatgpt.com/codex/install.ps1",
        "AppData/Local/Programs/OpenAI/Codex/bin",
        ".codex",
        (Agent.CODEX,),
    )
    AGY = ("agy", "", "https://antigravity.google/cli/install.ps1", "AppData/Local/agy/bin", ".gemini", (Agent.AGY,))

    def __init__(
        self,
        command: str,
        package: str,
        page: str,
        folder: str,
        data: str,
        agents: tuple[Agent, ...],
    ) -> None:
        self.command: str = command
        self.package: str = package
        self.page: str = page
        self.folder: str = folder
        self.data: str = data
        self.agents: tuple[Agent, ...] = agents


class Tools(Step):
    title: str = "tools"

    def apply(self) -> Iterator[Result]:
        for tool in Tool:
            if not any(self.context.has(agent) for agent in tool.agents):
                continue
            try:
                yield from self._add_tool(tool)
            except (SetupError, OSError) as error:
                yield Result(Status.FAIL, f"{tool.command}: {error}")

    def _add_tool(self, tool: Tool) -> Iterator[Result]:
        folder = self.context.home / tool.folder
        if tool.folder and not shutil.which(tool.command) and shutil.which(tool.command, path=str(folder)):
            add_path(folder, self.context.is_preview)
        if shutil.which(tool.command):
            self._add_data(tool)
            yield Result(Status.OK, f"{tool.command} found")
        elif self.context.is_preview:
            yield Result(Status.ADD, f"{tool.command} would be installed")
        else:
            self._install(tool)
            self._add_data(tool)
            yield Result(Status.ADD, f"{tool.command} installed")
            if tool.data:
                yield Result(Status.TODO, f"run {tool.command} once and log in")

    def _install(self, tool: Tool) -> None:
        winget = shutil.which("winget")
        if tool.folder:
            run_command(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"irm {tool.page} | iex"])
            add_path(self.context.home / tool.folder, self.context.is_preview)
        elif winget:
            run_command([winget, "install", "-e", "--id", tool.package, "--accept-source-agreements", "--accept-package-agreements"])
            self._load_path()
        else:
            raise SetupError(f"winget is missing, get it from {tool.page} and run setup again")
        if not shutil.which(tool.command):
            raise SetupError("installed but not found, run setup again in a new window")

    def _add_data(self, tool: Tool) -> None:
        if tool.data and not self.context.is_preview:
            (self.context.home / tool.data).mkdir(exist_ok=True)

    def _load_path(self) -> None:
        places = [
            (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
            (winreg.HKEY_CURRENT_USER, "Environment"),
        ]
        for root, place in places:
            try:
                with winreg.OpenKey(root, place) as key:
                    value = winreg.QueryValueEx(key, "Path")[0]
            except OSError:
                continue
            os.environ["PATH"] = f"{os.environ['PATH']}{os.pathsep}{os.path.expandvars(value)}"
