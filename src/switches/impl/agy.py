import os
import sys
import winreg
from pathlib import Path

from src.exceptions import SetupError
from src.models import Agent, Api
from src.switches.base import Switch
from src.utils import add_path, load_text, save_bytes


class AgySwitch(Switch):
    agent: Agent = Agent.AGY
    command: str = "/unused, /exp or /web in agy switches new windows any time"

    @property
    def shim(self) -> Path:
        return self.context.state / "bin" / "agy.cmd"

    def get_api(self) -> Api:
        if not self.shim.is_file():
            return Api.OWN
        text = load_text(self.shim)
        return next((api for api in Api.get_remotes() if f"--api {api.key}" in text), Api.UNUSED)

    def prepare(self) -> None:
        self._check_machine_path()
        add_path(self.shim.parent, False, True)

    def turn_on(self, api: Api) -> None:
        self.prepare()
        if not api.config:
            self.load_gateway(api)
        line = f'@"{sys.executable}" -B "{self.tool}" agy --api {api.key} %*\r\n'
        save_bytes(self.shim, line.encode("oem"))

    def turn_off(self) -> None:
        self.shim.unlink(missing_ok=True)

    def _check_machine_path(self) -> None:
        place = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, place) as key:
            value: str = winreg.QueryValueEx(key, "Path")[0]
        for entry in value.split(os.pathsep):
            if entry and (Path(os.path.expandvars(entry)) / "agy.exe").is_file():
                raise SetupError(f"agy.exe is on the system PATH ({entry}), remove it there to switch")
