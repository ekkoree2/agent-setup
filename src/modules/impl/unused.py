import subprocess
import sys
from collections.abc import Iterator

from src.exceptions import SetupError
from src.models import Agent, Api, Context, Result, Status
from src.modules.base import Step
from src.switches.base import Switch
from src.switches.impl.agy import AgySwitch
from src.switches.impl.claude import ClaudeSwitch
from src.switches.impl.codex import CodexSwitch
from src.utils import from_kit, get_files, load_json, save_bytes, save_json


def get_switches(context: Context) -> list[Switch]:
    kinds: tuple[type[Switch], ...] = (ClaudeSwitch, CodexSwitch, AgySwitch)
    return [kind(context) for kind in kinds if context.has(kind.agent)]


def sync_unused_files(context: Context) -> None:
    source = context.kit / "shared" / "unused"
    target = context.state / "unused"
    if not source.is_dir():
        return
    for part in get_files(source):
        dest = target / part
        data = from_kit((source / part).read_bytes(), context.home)
        if not dest.is_file() or dest.read_bytes() != data:
            save_bytes(dest, data)


def has_gateway_key(context: Context, api: Api, can_ask: bool = True) -> bool:
    if api in context.keys:
        return context.keys[api]
    tool = context.state / "unused" / "main.py"
    if not context.is_preview:
        sync_unused_files(context)
    elif not tool.is_file():
        return False
    ask = ["ask"] if can_ask and sys.stdin.isatty() and sys.stdout.isatty() else []
    command = [sys.executable, "-B", str(tool), "key", api.key, *ask]
    is_ok = subprocess.run(command, stdout=subprocess.PIPE).returncode == 0
    if is_ok or can_ask:
        context.keys[api] = is_ok
    return is_ok


class Gateway(Step):
    title: str = "gateway"

    def apply(self) -> Iterator[Result]:
        for api in Api.get_gateways():
            wanted_model = self.context.pick.gateway_models.get(api)
            wanted_smart = self.context.pick.gateway_smarts.get(api)
            if not wanted_model and not wanted_smart:
                continue
            path = self.context.kit / "shared" / "unused" / api.config
            config = load_json(path)
            models: dict[str, str] = config.get("models", {})
            is_changed = False
            for field, label, picked in (
                ("model", f"{api.key} everyday model", wanted_model),
                ("smart", f"{api.key} smart model", wanted_smart),
            ):
                if not picked:
                    continue
                if picked not in models:
                    raise SetupError(f"unknown {api.key} model '{picked}'")
                old = str(config.get(field) or "")
                if old == picked:
                    yield Result(Status.OK, f"{label} = {models[picked]}")
                    continue
                old_label = models.get(old, old or "none")
                config[field] = picked
                is_changed = True
                yield Result(Status.SET, f"{label}: {old_label} -> {models[picked]}")
            if is_changed and not self.context.is_preview:
                save_json(path, config)
                live = self.context.state / "unused" / api.config
                if live.parent.is_dir():
                    save_json(live, config)


class SwitchOff(Step):
    title: str = "api"
    should_check_key: bool = False

    def apply(self) -> Iterator[Result]:
        yield from self._drop_old()
        for switch in get_switches(self.context):
            current = switch.get_api()
            if not current.is_gateway:
                continue
            name = switch.agent.key
            target = self.context.apis.setdefault(switch.agent, current)
            if self.context.is_preview:
                if target is Api.OWN:
                    yield Result(Status.SET, f"{name} would go back to your own login")
                continue
            if self.should_check_key and target.is_gateway and not has_gateway_key(self.context, target):
                yield Result(Status.FAIL, f"{name} stays on {current.title}: no {target.title} api key")
                self.context.apis.pop(switch.agent, None)
                continue
            try:
                switch.turn_off()
            except (SetupError, OSError, ValueError, KeyError) as error:
                yield Result(Status.FAIL, f"{name} stays on {current.title}: {error}")
                continue
            if target is Api.OWN:
                yield Result(Status.SET, f"{name} is back on your own login")

    def _drop_old(self) -> Iterator[Result]:
        state = self.context.state
        old = [state / "bin" / f"{agent.key}-unused.cmd" for agent in Agent]
        old.extend(state / "unused" / "src" / "modules" / "impl" / f"{name}.py" for name in ("claude", "codex"))
        for path in old:
            if not path.is_file():
                continue
            name = path.relative_to(self.context.home).as_posix()
            if self.context.is_preview:
                yield Result(Status.SET, f"old {name} would be removed")
                continue
            self.context.backup.save(path)
            path.unlink()
            yield Result(Status.SET, f"old {name} removed")


class SafeOff(SwitchOff):
    should_check_key: bool = True


class SwitchOn(Step):
    title: str = "api"

    def apply(self) -> Iterator[Result]:
        yield from self._save_command()
        switches = [
            switch
            for switch in get_switches(self.context)
            if (target := self.context.apis.get(switch.agent)) is not None and target.is_gateway and target.fits(switch.agent)
        ]
        if self.context.is_preview:
            for switch in switches:
                target = self.context.apis[switch.agent]
                current = switch.get_api()
                has_gateway = self.context.pick.has_gateway(target)
                if current is target and not has_gateway:
                    yield Result(Status.OK, f"{switch.agent.key} already uses {target.title}")
                elif current is target:
                    yield Result(Status.SET, f"{switch.agent.key} would refresh {target.title}")
                else:
                    yield Result(Status.SET, f"{switch.agent.key} would use {target.title}")
            return
        if not switches:
            if not any(has_gateway_key(self.context, api, False) for api in Api.get_gateways()):
                yield Result(Status.TODO, "add a key to ~/.agent-setup/unused.key or exp.key before you switch gateways")
            return
        is_changed = False
        for api in Api.get_remotes():
            group = [switch for switch in switches if self.context.apis[switch.agent] is api]
            if not group:
                continue
            if not has_gateway_key(self.context, api):
                need = "login, run: agy web login" if api is Api.WEB else "api key"
                yield Result(Status.FAIL, f"no {api.title} {need}, so its tools stay on your own login")
                continue
            for switch in group:
                name = switch.agent.key
                if switch.is_on():
                    yield Result(Status.FAIL, f"{name} was not switched off cleanly, left as is")
                    continue
                try:
                    switch.turn_on(api)
                except (SetupError, OSError, ValueError, KeyError) as error:
                    yield Result(Status.FAIL, f"{name} stays on your own login: {error}")
                    continue
                is_changed = True
                yield Result(Status.SET, f"{name} uses {api.title}")
        if is_changed:
            yield Result(Status.TODO, "open a new window before you start them")

    def _save_command(self) -> Iterator[Result]:
        path = self.context.state / "setup.json"
        wanted = {"python": sys.executable, "main": str(self.context.kit.parent / "main.py")}
        status = Status.OK if load_json(path) == wanted else Status.SET
        if status is Status.SET and not self.context.is_preview:
            save_json(path, wanted)
        for switch in get_switches(self.context):
            if not self.context.is_preview:
                try:
                    switch.prepare()
                except (SetupError, OSError) as error:
                    yield Result(Status.TODO, f"{switch.agent.key} cannot switch to a gateway: {error}")
                    continue
            yield Result(status, switch.command)
