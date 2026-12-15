import threading
import time
from pathlib import Path

from src.utils import load_json, save_json


class Quota:
    def __init__(self, home: Path) -> None:
        self.path: Path = home / ".agent-setup" / "web" / "quota.json"
        self.lock: threading.Lock = threading.Lock()

    def get_marks(self) -> dict[str, float]:
        now = time.time()
        return {key: float(until) for key, until in load_json(self.path).items() if float(until) > now}

    def is_out(self, key: str) -> bool:
        return key in self.get_marks()

    def mark(self, key: str, seconds: float) -> None:
        with self.lock:
            save_json(self.path, {**self.get_marks(), key: time.time() + seconds})

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)
