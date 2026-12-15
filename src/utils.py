import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import winreg
from pathlib import Path
from typing import Any

from src.exceptions import SetupError


def load_text(path: Path) -> str:
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8-sig")


def load_json(path: Path) -> dict[str, Any]:
    text = load_text(path)
    if not text.strip():
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise SetupError(f"{path.name} is not valid json: {error}") from error


def peek_json(path: Path) -> dict[str, Any]:
    try:
        return load_json(path)
    except (SetupError, OSError, ValueError):
        return {}


def get_value(sources: tuple[dict[str, Any], ...], keys: tuple[str, ...]) -> Any:
    for source in sources:
        found: Any = source
        for key in keys:
            found = found.get(key) if isinstance(found, dict) else None
        if found is not None:
            return found
    return None


def drop_keys(data: dict[str, Any], taken: dict[str, Any]) -> dict[str, Any]:
    left: dict[str, Any] = {}
    for key, value in data.items():
        if key not in taken:
            left[key] = value
        elif isinstance(value, dict) and isinstance(taken[key], dict):
            left[key] = drop_keys(value, taken[key])
    return left


def restore_keys(data: dict[str, Any], old: dict[str, Any], keys: list[str]) -> None:
    for key in keys:
        if key in old:
            data[key] = old[key]
        else:
            data.pop(key, None)


def save_bytes(path: Path, data: bytes) -> None:
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f"{target.name}.tmp")
    temp.write_bytes(data)
    os.replace(temp, target)


def save_json(path: Path, data: dict[str, Any]) -> None:
    save_bytes(path, f"{json.dumps(data, indent=2, ensure_ascii=False)}\n".encode("utf-8"))


def drop_codex_note(text: str) -> str:
    match = re.search(r"^## Shared context in Codex\r?\n.*?(?=^## |\Z)", text, re.M | re.S)
    if not match or "claude_context.py" not in match.group(0):
        return text
    rest = (text[: match.start()] + text[match.end() :]).rstrip()
    return f"{rest}\n" if rest else ""


def get_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_files(paths: list[Path]) -> dict[Path, bytes]:
    return {path: path.read_bytes() if path.is_file() else b"" for path in paths}


def get_measure(root: Path) -> list[str]:
    return [sys.executable, "-B", str(root / "skills" / "token-optimizer" / "scripts" / "measure.py")]


def get_files(root: Path) -> list[Path]:
    if root.is_file():
        return [Path()]
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        part = path.relative_to(root)
        if not path.is_file() or {".trash", "__pycache__", "node_modules"} & set(part.parts):
            continue
        if ".claude-plugin/types/" in part.as_posix():
            continue
        files.append(part)
    return files


def to_kit(data: bytes, home: Path) -> bytes:
    python = Path(sys.executable)
    return (
        data.replace(str(python).encode("utf-8"), b"{{WINPYTHON}}")
        .replace(python.as_posix().encode("utf-8"), b"{{PYTHON}}")
        .replace(str(home).encode("utf-8"), b"{{WINHOME}}")
        .replace(home.as_posix().encode("utf-8"), b"{{HOME}}")
    )


def get_short_path(path: Path) -> str:
    if os.name != "nt" or " " not in str(path):
        return str(path)
    buffer = ctypes.create_unicode_buffer(1024)
    size = ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, 1024)
    return buffer.value if 0 < size < 1024 else str(path)


def from_kit(data: bytes, home: Path) -> bytes:
    python = Path(sys.executable)
    return (
        data.replace(b"{{WINPYTHON}}", str(python).encode("utf-8"))
        .replace(b"{{PYTHON}}", python.as_posix().encode("utf-8"))
        .replace(b"{{WINHOME}}", str(home).encode("utf-8"))
        .replace(b"{{HOME}}", home.as_posix().encode("utf-8"))
    )


def get_env(name: str) -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, name)
            return str(value)
    except OSError:
        return None


def set_env(name: str, value: str, is_preview: bool) -> bool:
    if get_env(name) == value:
        return False
    if is_preview:
        return True
    os.environ[name] = value
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 5000, None)
    return True


def add_path(folder: Path, is_preview: bool, is_first: bool = False) -> bool:
    os.environ["PATH"] = f"{os.environ['PATH']}{os.pathsep}{folder}"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value, kind = "", winreg.REG_EXPAND_SZ
    entries = [entry for entry in value.split(os.pathsep) if entry]
    others = [entry for entry in entries if Path(os.path.expandvars(entry)) != folder]
    if len(others) != len(entries) and (not is_first or Path(os.path.expandvars(entries[0])) == folder):
        return False
    if is_preview:
        return True
    wanted = [str(folder), *others] if is_first else [*entries, str(folder)]
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "Path", 0, kind, os.pathsep.join(wanted))
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 5000, None)
    return True


def run_command(command: list[str], limit: int = 600) -> str:
    name = Path(command[0]).stem
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=limit,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SetupError(f"{name} failed: {error}") from error
    if result.returncode != 0:
        lines = (result.stderr.strip() or result.stdout.strip()).splitlines()
        raise SetupError(f"{name} failed: {lines[-1] if lines else result.returncode}")
    return result.stdout


def load_output(command: list[str]) -> Any:
    output = run_command(command)
    try:
        return json.loads(output)
    except json.JSONDecodeError as error:
        raise SetupError(f"{Path(command[0]).stem} gave no json: {output[:200]}") from error
