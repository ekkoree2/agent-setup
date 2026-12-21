import sys
from collections.abc import Iterator

from src.exceptions import SetupError
from src.models import Agent, Api, Context, Result, Status
from src.modules.base import Step
from src.modules.impl.agy import Agy
from src.modules.impl.codex import Codex
from src.modules.impl.settings import Settings
from src.modules.impl.unused import get_switches, has_gateway_key, sync_unused_files
from src.switches.impl.claude import ClaudeSwitch
from src.switches.impl.codex import CodexSwitch
from src.utils import load_json, save_json


def _has_own_pick(context: Context, agent: Agent) -> bool:
    if agent is Agent.CLAUDE:
        return bool(context.pick.to_settings())
    if agent is Agent.CODEX:
        return context.pick.codex_effort is not None
    return context.pick.agy_effort is not None


class FastOff(Step):
    title: str = "api"

    def apply(self) -> Iterator[Result]:
        for switch in get_switches(self.context):
            current = switch.get_api()
            if not current.is_gateway:
                continue
            agent = switch.agent
            target = self.context.apis.setdefault(agent, current)
            has_gateway = self.context.pick.has_gateway(target)
            needs_refresh = _has_own_pick(self.context, agent) or (
                has_gateway and agent in (Agent.CLAUDE, Agent.CODEX)
            )
            if target is current and not needs_refresh:
                continue
            if target.is_gateway and not has_gateway_key(self.context, target):
                need = "login, run: agy web login" if target is Api.WEB else "api key"
                yield Result(Status.FAIL, f"{agent.key} stays on {current.title}: no {target.title} {need}")
                continue
            try:
                switch.turn_off()
            except (SetupError, OSError, ValueError, KeyError) as error:
                yield Result(Status.FAIL, f"{agent.key} stays on {current.title}: {error}")
                continue
            if target is Api.OWN:
                yield Result(Status.SET, f"{agent.key} is back on your own login")


class FastSettings(Step):
    title: str = "claude settings"

    def apply(self) -> Iterator[Result]:
        if ClaudeSwitch(self.context).is_on():
            return
        yield from Settings(self.context).apply_pick()


class FastCodex(Step):
    title: str = "codex"

    def apply(self) -> Iterator[Result]:
        if CodexSwitch(self.context).is_on():
            return
        yield from Codex(self.context).apply_pick()


class FastAgy(Step):
    title: str = "agy"

    def apply(self) -> Iterator[Result]:
        yield from Agy(self.context).apply_pick()


class FastOn(Step):
    title: str = "api"

    def apply(self) -> Iterator[Result]:
        wanted = [
            switch
            for switch in get_switches(self.context)
            if (target := self.context.apis.get(switch.agent)) is not None
            and target.is_gateway
            and not switch.is_on()
        ]
        if not wanted:
            return
        sync_unused_files(self.context)
        path = self.context.state / "setup.json"
        setup_cmd = {"python": sys.executable, "main": str(self.context.kit.parent / "main.py")}
        if load_json(path) != setup_cmd:
            save_json(path, setup_cmd)
        is_changed = False
        for api in Api.get_remotes():
            group = [switch for switch in wanted if self.context.apis[switch.agent] is api]
            if not group:
                continue
            if not has_gateway_key(self.context, api):
                need = "login, run: agy web login" if api is Api.WEB else "api key"
                yield Result(Status.FAIL, f"no {api.title} {need}, so its tools stay on your own login")
                continue
            for switch in group:
                name = switch.agent.key
                try:
                    switch.prepare()
                    switch.turn_on(api)
                except (SetupError, OSError, ValueError, KeyError) as error:
                    yield Result(Status.FAIL, f"{name} stays on your own login: {error}")
                    continue
                is_changed = True
                yield Result(Status.SET, f"{name} uses {api.title}")
        if is_changed:
            yield Result(Status.TODO, "open a new window before you start them")
