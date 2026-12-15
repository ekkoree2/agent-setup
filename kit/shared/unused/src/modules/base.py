import ctypes
import os
import signal
import subprocess
import threading
from abc import ABC, abstractmethod
from pathlib import Path

from src.models import Config, Gateway
from src.utils import find_program


class Launcher(ABC):
    name: str = ""

    def __init__(self, home: Path, gateway: Gateway, config: Config, key: str, arguments: list[str]) -> None:
        self.home: Path = home
        self.gateway: Gateway = gateway
        self.config: Config = config
        self.key: str = key
        self.arguments: list[str] = arguments
        self.overlay: Path = home / ".agent-setup" / "run" / "unused" / f"{self.name}-{os.getpid()}.json"
        self.lock: threading.Lock = threading.Lock()

    @abstractmethod
    def get_command(self, program: str) -> list[str]:
        raise NotImplementedError

    @abstractmethod
    def get_env(self, env: dict[str, str]) -> dict[str, str]:
        raise NotImplementedError

    @abstractmethod
    def restore(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        self.overlay.unlink(missing_ok=True)

    def run(self) -> int:
        program = find_program(self.name)
        hidden = {item.env_key for item in Gateway}
        env = {name: value for name, value in os.environ.items() if name not in hidden}
        command = self.get_command(program)
        on_close = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)(self._on_close)
        ctypes.windll.kernel32.SetConsoleCtrlHandler(on_close, 1)
        signal.signal(signal.SIGINT, lambda *_: None)
        try:
            return subprocess.call(command, env=self.get_env(env))
        finally:
            self._finish()

    def _finish(self) -> None:
        with self.lock:
            self.restore()
            self.close()

    def _on_close(self, event: int) -> int:
        if event >= 2:
            self._finish()
        return 0
