import json
import os
from pathlib import Path
from typing import Any

from src.exceptions import UnusedError


def load_text(path: Path) -> str:
    if not path.is_file():
        return ""
    return path.read_bytes().decode("utf-8-sig")


def load_json(path: Path) -> dict[str, Any]:
    text = load_text(path)
    return json.loads(text) if text.strip() else {}


def save_text(path: Path, text: str) -> None:
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f"{target.name}.tmp")
    temp.write_bytes(text.encode("utf-8"))
    os.replace(temp, target)


def save_json(path: Path, data: dict[str, Any]) -> None:
    save_text(path, f"{json.dumps(data, indent=2, ensure_ascii=False)}\n")


def find_program(name: str) -> str:
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        program = Path(entry) / f"{name}.exe"
        if entry and program.is_file():
            return str(program)
    raise UnusedError(f"{name} is not installed, run setup.bat first")


def restore_keys(path: Path, old: dict[str, Any], keys: list[str]) -> None:
    if not keys:
        return
    live = load_json(path)
    for key in keys:
        if key in old:
            live[key] = old[key]
        else:
            live.pop(key, None)
    save_json(path, live)
