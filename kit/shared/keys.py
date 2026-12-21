import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from enum import Enum
from pathlib import Path


class KeyEvent(ctypes.Structure):
    _fields_ = [
        ("down", wintypes.BOOL),
        ("repeat", wintypes.WORD),
        ("code", wintypes.WORD),
        ("scan", wintypes.WORD),
        ("char", wintypes.WCHAR),
        ("state", wintypes.DWORD),
    ]


class Event(ctypes.Union):
    _fields_ = [("key", KeyEvent), ("pad", ctypes.c_byte * 16)]


class Record(ctypes.Structure):
    _fields_ = [("kind", wintypes.WORD), ("event", Event)]


class Coord(ctypes.Structure):
    _fields_ = [("x", wintypes.SHORT), ("y", wintypes.SHORT)]


class Rect(ctypes.Structure):
    _fields_ = [("left", wintypes.SHORT), ("top", wintypes.SHORT), ("right", wintypes.SHORT), ("bottom", wintypes.SHORT)]


class Screen(ctypes.Structure):
    _fields_ = [("size", Coord), ("cursor", Coord), ("color", wintypes.WORD), ("window", Rect), ("biggest", Coord)]


class Entry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("usage", wintypes.DWORD),
        ("pid", wintypes.DWORD),
        ("heap", ctypes.c_size_t),
        ("module", wintypes.DWORD),
        ("threads", wintypes.DWORD),
        ("parent", wintypes.DWORD),
        ("priority", wintypes.LONG),
        ("flags", wintypes.DWORD),
        ("name", wintypes.WCHAR * 260),
    ]


class Text(ctypes.Structure):
    _fields_ = [("length", wintypes.USHORT), ("size", wintypes.USHORT), ("data", ctypes.c_void_p)]


class Key(Enum):
    ENTER = ("\r", 0x0D, 0)
    NEW_LINE = ("\n", 0x4A, 0x0008)

    def __init__(self, char: str, code: int, state: int) -> None:
        self.char: str = char
        self.code: int = code
        self.state: int = state


kernel = ctypes.WinDLL("kernel32", use_last_error=True)
user = ctypes.WinDLL("user32", use_last_error=True)
shell = ctypes.WinDLL("shell32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
kernel.CreateFileW.restype = wintypes.HANDLE
kernel.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
kernel.CloseHandle.argtypes = [wintypes.HANDLE]
kernel.AttachConsole.argtypes = [wintypes.DWORD]
kernel.WriteConsoleInputW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Record), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
kernel.GetConsoleScreenBufferInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Screen)]
kernel.ReadConsoleOutputCharacterW.argtypes = [
    wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, Coord, ctypes.POINTER(wintypes.DWORD),
]
user.VkKeyScanW.restype = ctypes.c_short
user.VkKeyScanW.argtypes = [wintypes.WCHAR]
kernel.OpenProcess.restype = wintypes.HANDLE
kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel.LocalFree.argtypes = [wintypes.LPVOID]
shell.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
shell.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
ntdll.NtQueryInformationProcess.argtypes = [
    wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG),
]


def is_bad(handle: int | None) -> bool:
    return handle in (None, 0, wintypes.HANDLE(-1).value)


def get_parents() -> dict[int, tuple[int, str]]:
    snap = kernel.CreateToolhelp32Snapshot(0x2, 0)
    if is_bad(snap):
        return {}
    found: dict[int, tuple[int, str]] = {}
    entry = Entry()
    entry.size = ctypes.sizeof(Entry)
    ok = kernel.Process32FirstW(snap, ctypes.byref(entry))
    while ok:
        found[entry.pid] = (entry.parent, entry.name.lower())
        ok = kernel.Process32NextW(snap, ctypes.byref(entry))
    kernel.CloseHandle(snap)
    return found


def find_app(name: str) -> int:
    parents = get_parents()
    pid = os.getpid()
    seen: set[int] = set()
    while pid in parents and pid not in seen:
        seen.add(pid)
        parent, exe = parents[pid]
        if exe == name and pid != os.getpid():
            return pid
        pid = parent
    return 0


def get_line(pid: int) -> str:
    handle = kernel.OpenProcess(0x1000, False, pid) if pid else None
    if is_bad(handle):
        return ""
    size = wintypes.ULONG(0)
    ntdll.NtQueryInformationProcess(handle, 60, None, 0, ctypes.byref(size))
    data = ctypes.create_string_buffer(max(size.value, ctypes.sizeof(Text)))
    error = ntdll.NtQueryInformationProcess(handle, 60, data, len(data), ctypes.byref(size))
    kernel.CloseHandle(handle)
    text = Text.from_buffer(data)
    return "" if error or not text.data else ctypes.wstring_at(text.data, text.length // 2)


def get_args(pid: int) -> list[str]:
    line = get_line(pid)
    if not line:
        return []
    count = ctypes.c_int(0)
    parts = shell.CommandLineToArgvW(line, ctypes.byref(count))
    if not parts:
        return []
    args = [str(part) for part in parts[:count.value]]
    kernel.LocalFree(parts)
    return args


def is_gui(pid: int) -> bool:
    return any(arg in ("app-server", "acp") for arg in get_args(pid)[1:])


def attach(pid: int) -> bool:
    kernel.FreeConsole()
    return bool(kernel.AttachConsole(pid))


def can_attach(pid: int) -> bool:
    is_ok = attach(pid)
    kernel.FreeConsole()
    return is_ok


def open_console(name: str) -> int | None:
    handle = kernel.CreateFileW(name, 0xC0000000, 3, None, 3, 0, None)
    return None if is_bad(handle) else handle


def get_records(text: str) -> list[Record]:
    records: list[Record] = []
    data = text.encode("utf-16-le", errors="surrogatepass")
    for i in range(0, len(data), 2):
        char = chr(int.from_bytes(data[i:i + 2], "little"))
        key = next((key for key in Key if key.char == char), None)
        if key:
            code, state = key.code, key.state
        else:
            found = user.VkKeyScanW(char) if not 0xD800 <= ord(char) <= 0xDFFF else -1
            code, state = (found & 0xFF, 0) if found != -1 else (0, 0)
        scan = user.MapVirtualKeyW(code, 0)
        for down in (True, False):
            record = Record()
            record.kind = 1
            record.event.key = KeyEvent(down, 1, code, scan, char, state)
            records.append(record)
    return records


def type_text(text: str) -> bool:
    handle = open_console("CONIN$")
    if handle is None:
        return False
    records = get_records(text)
    array = (Record * len(records))(*records)
    written = wintypes.DWORD()
    is_ok = bool(kernel.WriteConsoleInputW(handle, array, len(records), ctypes.byref(written)))
    kernel.CloseHandle(handle)
    return is_ok and written.value == len(records)


def read_screen() -> list[str]:
    handle = open_console("CONOUT$")
    if handle is None:
        return []
    screen = Screen()
    lines: list[str] = []
    if kernel.GetConsoleScreenBufferInfo(handle, ctypes.byref(screen)):
        width = screen.size.x
        for y in range(screen.window.top, screen.window.bottom + 1):
            buffer = ctypes.create_unicode_buffer(width)
            count = wintypes.DWORD()
            kernel.ReadConsoleOutputCharacterW(handle, buffer, width, Coord(0, y), ctypes.byref(count))
            line = buffer.value.strip()
            if line:
                lines.append(line)
    kernel.CloseHandle(handle)
    return lines


def is_busy(lines: list[str]) -> bool:
    return any(hint in line.lower() for line in lines[-3:] for hint in ("esc to cancel", "esc to interrupt"))


def wait_idle(seconds: float) -> None:
    end = time.time() + seconds
    calm = 0
    while time.time() < end and calm < 2:
        calm = 0 if is_busy(read_screen()) else calm + 1
        time.sleep(0.25)


def get_keys(text: str) -> str:
    return text.strip().replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ") + "\r"


def launch(command: list[str]) -> bool:
    for flags in (subprocess.DETACHED_PROCESS | subprocess.CREATE_BREAKAWAY_FROM_JOB, subprocess.DETACHED_PROCESS):
        try:
            subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
            return True
        except OSError:
            continue
    return False


def start(pid: int, steps: list[str], app: str = "") -> bool:
    folder = Path(tempfile.gettempdir()) / "agent-setup-fresh-start"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"keys-{pid}-{time.time_ns()}.json"
        path.write_text(json.dumps(steps), encoding="utf-8")
    except OSError:
        return False
    command = [sys.executable, "-B", str(Path(__file__).resolve()), str(pid), str(path)]
    if launch(command + ([app] if app else [])):
        return True
    path.unlink(missing_ok=True)
    return False


def send(app: str, steps: list[str]) -> bool:
    pid = find_app(app)
    return bool(pid) and not is_gui(pid) and can_attach(pid) and start(pid, steps)


def is_interactive(pid: int, app: str) -> bool:
    args = get_args(pid)
    if not args or Path(args[0]).stem.lower() != Path(app).stem or app not in ("codex.exe", "agy.exe"):
        return False
    for arg in args[1:]:
        if arg in ("app-server", "acp", "exec", "e", "review", "mcp-server", "debug", "--json", "--print"):
            return False
        if app == "agy.exe" and (arg.startswith("-p") or arg.split("=")[0] in ("--prompt", "--output-format")):
            return False
    return True


def send_prompt(app: str, text: str) -> bool:
    pid = find_app(app)
    return bool(pid) and is_interactive(pid, app) and can_attach(pid) and start(pid, [text], app)


def is_chat_id(text: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_-]+", text))


def enter(text: str) -> bool:
    if not type_text(text):
        return False
    time.sleep(0.5)
    return type_text("\r")


def send_after(text: str) -> bool:
    end = time.time() + 30
    while time.time() < end:
        time.sleep(0.5)
        lines = read_screen()
        is_open = not any("Resuming session" in line for line in lines)
        if is_open and any(line.startswith("› Ask Codex") for line in lines[-5:]):
            text = text.strip().replace("\r\n", "\n").replace("\r", "\n")
            return enter(f" {text}" if text.startswith(("/", "!")) else text)
    return False


def restart(app: str, chat_id: str, text: str = "") -> bool:
    pid = find_app(f"{app}.exe")
    return bool(pid) and is_chat_id(chat_id) and is_interactive(pid, f"{app}.exe") and can_attach(pid) and start(pid, [chat_id, text] if text else [chat_id], "restart")


def relaunch(pid: int, app: str, chat_id: str) -> bool:
    if not is_chat_id(chat_id):
        return False
    if app == "codex":
        args = f'--no-daemon resume "{chat_id}"'
    elif app == "agy":
        args = f'--conversation "{chat_id}"'
    else:
        return False
    handle = kernel.OpenProcess(0x100000, False, pid)
    if is_bad(handle):
        return False
    result = kernel.WaitForSingleObject(handle, 10000)
    kernel.CloseHandle(handle)
    if result != 0:
        return False
    time.sleep(0.3)
    return type_text(f"{app} {args}\r")


def main() -> int:
    if len(sys.argv) not in (3, 4):
        return 1
    path = Path(sys.argv[2])
    try:
        steps = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 1
    path.unlink(missing_ok=True)
    if not isinstance(steps, list) or not attach(int(sys.argv[1])):
        return 1
    time.sleep(0.3)
    if len(sys.argv) == 4:
        pid = int(sys.argv[1])
        app = sys.argv[3]
        if app == "restart":
            if len(steps) not in (1, 2):
                return 1
            args = get_args(pid)
            name = Path(args[0]).stem.lower() if args else ""
            chat_id = str(steps[0])
            wait_idle(120)
            if name not in ("codex", "agy") or not is_interactive(pid, f"{name}.exe") or is_busy(read_screen()):
                return 1
            is_out = enter("/exit") if name == "codex" else type_text("/exit\r")
            if not is_out or not relaunch(pid, name, chat_id):
                return 1
            return 0 if len(steps) == 1 or send_after(str(steps[1])) else 1
        wait_idle(10)
        if not is_interactive(pid, app) or is_busy(read_screen()) or len(steps) != 1:
            return 1
        text = str(steps[0])
        if not text.startswith("Goal: ") or not text.isprintable() or not type_text(text):
            return 1
        time.sleep(0.3)
        return 0 if is_interactive(pid, app) and not is_busy(read_screen()) and type_text("\r") else 1
    for step in steps:
        wait_idle(20)
        type_text(get_keys(str(step)))
        time.sleep(1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
