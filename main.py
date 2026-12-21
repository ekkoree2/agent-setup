import argparse
import sys
from pathlib import Path

from src.console.menu import Menu
from src.console.printer import Printer
from src.exceptions import SetupError
from src.models import Agent, Api, Context, Effort, Family, Mode, Pair, Pick, Result, Status
from src.modules.base import Step
from src.modules.impl.agy import Agy
from src.modules.impl.apply import FastAgy, FastCodex, FastOff, FastOn, FastSettings
from src.modules.impl.codex import Codex
from src.modules.impl.files import Files
from src.modules.impl.optimizer import Optimizer
from src.modules.impl.plugins import Plugins
from src.modules.impl.settings import Settings
from src.modules.impl.tools import Tools
from src.modules.impl.unused import Gateway, SafeOff, SwitchOff, SwitchOn
from src.storage.backup import Backup
from src.storage.state import load_state
from src.usage import get_snapshot


def get_agents(raw: str) -> tuple[Agent, ...]:
    if not raw.strip():
        return tuple(Agent)
    by_key = {agent.key: agent for agent in Agent}
    picked: list[Agent] = []
    for part in raw.split(","):
        name = part.strip().lower()
        if not name:
            continue
        if name not in by_key:
            names = ", ".join(by_key)
            raise SetupError(f"unknown agent '{name}', pick from: {names}")
        agent = by_key[name]
        if agent not in picked:
            picked.append(agent)
    if not picked:
        return tuple(Agent)
    return tuple(picked)


def get_steps(mode: Mode) -> list[type[Step]]:
    if mode is Mode.SWITCH:
        return [SafeOff, SwitchOn]
    if mode is Mode.APPLY:
        return [Gateway, FastOff, FastSettings, FastCodex, FastAgy, FastOn]
    return [Gateway, SwitchOff, Tools, Files, Plugins, Settings, Optimizer, Codex, Agy, SwitchOn]


def run_once(
    home: Path,
    kit: Path,
    agents: tuple[Agent, ...],
    mode: Mode,
    is_forced: bool,
    pick: Pick,
    apis: dict[Agent, Api],
    is_interactive: bool = False,
) -> Printer:
    printer = Printer()
    if is_interactive:
        printer.clear_screen()
    printer.show_header(agents, mode, is_forced)
    if mode is Mode.USAGE:
        printer.show_usage([get_snapshot(home, agent) for agent in agents])
        return printer
    context = Context(
        home=home,
        kit=kit,
        backup=Backup(home),
        agents=agents,
        is_preview=mode is Mode.PREVIEW,
        is_forced=is_forced,
        pick=pick,
        apis=apis,
    )
    for kind in get_steps(mode):
        step = kind(context)
        try:
            for result in step.save() if mode is Mode.SAVE else step.apply():
                printer.show(step.title, result)
        except (SetupError, OSError, ValueError, KeyError) as error:
            printer.show(step.title, Result(Status.FAIL, f"{type(error).__name__}: {error}"))
    printer.show_summary(context, mode)
    return printer


def run_menu(home: Path, kit: Path) -> int:
    menu = Menu(load_state(home, kit))
    while True:
        choice = menu.choose()
        if choice is None:
            return 0
        if choice == "reload":
            menu.reload(load_state(home, kit), clear_picks=True)
            menu.notice = "reloaded from disk"
            menu.notice_color = "92"
            continue
        agents, mode, is_forced, pick, apis = choice
        while True:
            printer = run_once(home, kit, agents, mode, is_forced, pick, apis, True)
            after = printer.ask_after(mode, printer.has_kept(), is_forced)
            if after == "quit":
                printer.clear_screen()
                return 0
            if after == "apply":
                mode = Mode.SETUP
                continue
            if after == "force":
                mode = Mode.SETUP
                is_forced = True
                continue
            if after == "refresh":
                continue
            should_clear = mode in (Mode.SETUP, Mode.APPLY, Mode.SAVE, Mode.SWITCH)
            menu.reload(load_state(home, kit), clear_picks=should_clear)
            break


def run_quick(home: Path, kit: Path) -> int:
    agents = tuple(Agent)
    is_forced = False
    while True:
        printer = run_once(home, kit, agents, Mode.SETUP, is_forced, Pick(), {}, True)
        after = printer.ask_after(Mode.SETUP, printer.has_kept(), is_forced, True)
        if after == "force":
            is_forced = True
            continue
        if after == "menu":
            return run_menu(home, kit)
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="agent-setup")
    parser.add_argument("mode", nargs="?", default=None, choices=[*(mode.value for mode in Mode), "menu"])
    parser.add_argument("--only", "-a", default="", help="comma-separated agents: claude,codex,agy")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--yes", "-y", action="store_true")
    parser.add_argument(
        "--api",
        choices=[api.key for api in Api],
        help="own login, unused.market, or experientiallabs.ai",
    )
    parser.add_argument("--models", choices=[pair.key for pair in Pair], help="claude main model + advisor")
    for family in Family:
        parser.add_argument(f"--{family.key}-effort", choices=[effort.value for effort in Effort])
    parser.add_argument("--codex-effort", choices=[effort.value for effort in Effort])
    parser.add_argument("--agy-effort", choices=[effort.value for effort in Effort])
    for api in Api.get_gateways():
        parser.add_argument(f"--{api.key}-model", help=f"{api.title} everyday model id")
        parser.add_argument(f"--{api.key}-smart", help=f"{api.title} hard thinking model id")
    arguments = parser.parse_args()
    pick = Pick(
        pair=next((pair for pair in Pair if pair.key == arguments.models), None),
        efforts={
            family: Effort(value) for family in Family if (value := getattr(arguments, f"{family.key}_effort"))
        },
        codex_effort=Effort(arguments.codex_effort) if arguments.codex_effort else None,
        agy_effort=Effort(arguments.agy_effort) if arguments.agy_effort else None,
        gateway_models={
            api: value for api in Api.get_gateways() if (value := getattr(arguments, f"{api.key}_model"))
        },
        gateway_smarts={
            api: value for api in Api.get_gateways() if (value := getattr(arguments, f"{api.key}_smart"))
        },
    )
    home = Path.home()
    kit = Path(__file__).resolve().parent / "kit"
    has_flags = bool(arguments.only or arguments.yes or arguments.force or pick.has_any() or arguments.api)
    is_tty = sys.stdin.isatty() and sys.stdout.isatty()
    if arguments.mode == "menu":
        if has_flags:
            parser.error("menu takes no other flags")
        if not is_tty:
            parser.error("menu needs an interactive terminal")
        return run_menu(home, kit)
    if arguments.mode is None and not has_flags and is_tty:
        return run_quick(home, kit)
    mode = Mode(arguments.mode or Mode.SETUP.value)
    try:
        agents = get_agents(arguments.only)
    except SetupError as error:
        parser.error(str(error))
    is_forced = arguments.force
    config_modes = (Mode.SETUP, Mode.APPLY, Mode.PREVIEW)
    if pick.to_settings() and (Agent.CLAUDE not in agents or mode not in config_modes):
        parser.error("model flags need claude with setup, apply or preview")
    if pick.codex_effort and (Agent.CODEX not in agents or mode not in config_modes):
        parser.error("--codex-effort needs codex with setup, apply or preview")
    if pick.agy_effort and (Agent.AGY not in agents or mode not in config_modes):
        parser.error("--agy-effort needs agy with setup, apply or preview")
    if pick.has_gateway() and mode not in config_modes:
        parser.error("gateway model flags need setup, apply or preview")
    if arguments.api and mode not in (Mode.SETUP, Mode.APPLY, Mode.PREVIEW, Mode.SWITCH):
        parser.error("--api needs setup, apply, preview or switch")
    if mode is Mode.SWITCH and not arguments.api:
        parser.error("switch needs --api")
    if mode is Mode.APPLY and not pick.has_any() and not arguments.api:
        parser.error("apply needs a model, effort, or --api flag")
    if arguments.api and not any(Api.from_key(arguments.api).fits(agent) for agent in agents):
        parser.error(f"--api {arguments.api} only works with agy")
    apis = {agent: api for agent in agents if arguments.api and (api := Api.from_key(arguments.api)).fits(agent)}
    printer = run_once(home, kit, agents, mode, is_forced, pick, apis)
    return 1 if printer.has_failed() else 0


if __name__ == "__main__":
    sys.exit(main())
