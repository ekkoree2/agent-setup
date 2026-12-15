import base64
import json
import os
import secrets
import socket
import struct
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from src.exceptions import LoginError
from src.storage.cookies import Cookies


def get_default_browser() -> str:
    try:
        import winreg

        choice = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, choice) as key:
            name = str(winreg.QueryValueEx(key, "ProgId")[0])
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{name}\shell\open\command") as key:
            command = str(winreg.QueryValueEx(key, "")[0]).strip()
    except (ImportError, OSError):
        return ""
    path = command[1:].split('"', 1)[0] if command.startswith('"') else command.split(" ", 1)[0]
    names = ("chrome.exe", "msedge.exe", "brave.exe", "vivaldi.exe", "chromium.exe", "opera.exe")
    return path if Path(path).name.lower() in names and Path(path).is_file() else ""


def get_data_folder(path: str) -> Path | None:
    folders = {
        "chrome.exe": "Google/Chrome",
        "msedge.exe": "Microsoft/Edge",
        "brave.exe": "BraveSoftware/Brave-Browser",
        "vivaldi.exe": "Vivaldi",
        "chromium.exe": "Chromium",
    }
    name = folders.get(Path(path).name.lower())
    local = os.environ.get("LOCALAPPDATA", "")
    return Path(local) / name / "User Data" if name and local else None


def get_open_port(folder: Path) -> str:
    port_file = folder / "DevToolsActivePort"
    if not port_file.is_file():
        return ""
    lines = port_file.read_text(encoding="utf-8", errors="replace").split()
    if len(lines) < 2 or not lines[0].isdigit():
        return ""
    try:
        socket.create_connection(("127.0.0.1", int(lines[0])), 2).close()
    except OSError:
        return ""
    return f"ws://127.0.0.1:{lines[0]}{lines[1]}"


def find_browser() -> str:
    default = get_default_browser()
    if default:
        return default
    places = [os.environ.get(name, "") for name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    names = (
        "Google/Chrome/Application/chrome.exe",
        "Microsoft/Edge/Application/msedge.exe",
        "BraveSoftware/Brave-Browser/Application/brave.exe",
    )
    for name in names:
        for place in places:
            path = Path(place) / name
            if place and path.is_file():
                return str(path)
    raise LoginError("your default browser cannot share its login and no chrome, edge or brave was found, use: agy web login paste")


class Socket:
    def __init__(self, url: str, timeout: float = 10) -> None:
        parts = urlsplit(url)
        self.sock: socket.socket = socket.create_connection((parts.hostname or "127.0.0.1", parts.port or 80), timeout)
        self.count: int = 0
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        hello = (
            f"GET {parts.path} HTTP/1.1\r\nHost: {parts.netloc}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(hello.encode())
        reply = b""
        while b"\r\n\r\n" not in reply:
            piece = self.sock.recv(4096)
            if not piece:
                raise LoginError("browser closed the debug socket")
            reply += piece
        if b" 101 " not in reply.split(b"\r\n", 1)[0]:
            raise LoginError("browser refused the debug socket")
        self.rest: bytes = reply.split(b"\r\n\r\n", 1)[1]
        self.sock.settimeout(30)

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.count += 1
        self._send(json.dumps({"id": self.count, "method": method, "params": params or {}}).encode())
        while True:
            data: dict[str, Any] = json.loads(self._read())
            if data.get("id") == self.count:
                if "error" in data:
                    raise LoginError(f"browser: {data['error'].get('message')}")
                return data.get("result") or {}

    def close(self) -> None:
        self.sock.close()

    def _send(self, data: bytes) -> None:
        mask = secrets.token_bytes(4)
        size = len(data)
        if size < 126:
            head = struct.pack("!BB", 0x81, 0x80 | size)
        elif size < 65536:
            head = struct.pack("!BBH", 0x81, 0xFE, size)
        else:
            head = struct.pack("!BBQ", 0x81, 0xFF, size)
        self.sock.sendall(head + mask + bytes(byte ^ mask[index % 4] for index, byte in enumerate(data)))

    def _take(self, size: int) -> bytes:
        while len(self.rest) < size:
            piece = self.sock.recv(65536)
            if not piece:
                raise LoginError("browser closed the debug socket")
            self.rest += piece
        data, self.rest = self.rest[:size], self.rest[size:]
        return data

    def _read(self) -> bytes:
        message = b""
        while True:
            first, second = self._take(2)
            size = second & 0x7F
            if size == 126:
                size = struct.unpack("!H", self._take(2))[0]
            elif size == 127:
                size = struct.unpack("!Q", self._take(8))[0]
            data = self._take(size)
            kind = first & 0x0F
            if kind == 8:
                raise LoginError("browser closed the debug socket")
            if kind in (0, 1, 2):
                message += data
                if first & 0x80:
                    return message


class Browser:
    def __init__(self, cookies: Cookies, is_hidden: bool) -> None:
        self.cookies: Cookies = cookies
        self.is_hidden: bool = is_hidden
        self.process: subprocess.Popen[bytes] | None = None

    @staticmethod
    def can_use_main() -> bool:
        return get_data_folder(find_browser()) is not None

    @staticmethod
    def is_main_open() -> bool:
        folder = get_data_folder(find_browser())
        return bool(folder and get_open_port(folder))

    @staticmethod
    def grab_open() -> dict[str, str]:
        folder = get_data_folder(find_browser())
        url = get_open_port(folder) if folder else ""
        if not url:
            raise LoginError("browser is not in debug mode")
        debug = Socket(url, 15)
        try:
            return Cookies.from_list(debug.call("Storage.getCookies").get("cookies") or [])
        finally:
            debug.close()

    def login_main(self, wait: float) -> dict[str, str]:
        path = find_browser()
        folder = get_data_folder(path)
        if not folder:
            raise LoginError("your default browser cannot share its login")
        end = time.time() + wait
        url = get_open_port(folder) or self._start_main(path, folder, end)
        debug = Socket(url, 30)
        try:
            opened = False
            while time.time() < end:
                last = Cookies.from_list(debug.call("Storage.getCookies").get("cookies") or [])
                if last.get("__Secure-1PSID") and last.get("__Secure-1PSIDTS"):
                    self.cookies.save(last)
                    return last
                if not opened:
                    debug.call("Target.createTarget", {"url": "https://gemini.google.com/app"})
                    opened = True
                time.sleep(1.5)
            raise LoginError("not logged in to google, open gemini.google.com in your browser and sign in")
        finally:
            debug.close()

    def _start_main(self, path: str, folder: Path, end: float) -> str:
        was_open = self._stop_main(Path(path).name, end)
        (folder / "DevToolsActivePort").unlink(missing_ok=True)
        command = [path, f"--user-data-dir={folder}", "--remote-debugging-port=0", "--remote-allow-origins=*"]
        command.append("--restore-last-session" if was_open else "https://gemini.google.com/app")
        if self.is_hidden:
            command[1:1] = ["--headless=new", "--disable-gpu"]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if self.is_hidden else 0
        self.process = subprocess.Popen(command, creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        while time.time() < end:
            url = get_open_port(folder)
            if url:
                return url
            time.sleep(0.5)
        raise LoginError("browser did not open its debug port, run: agy web login profile")

    def _stop_main(self, name: str, end: float) -> bool:
        if not self._is_running(name):
            return False
        self._run_quiet(["taskkill", "/IM", name])
        stop_by = min(time.time() + 12, end)
        while time.time() < stop_by and self._is_running(name):
            time.sleep(0.5)
        if self._is_running(name):
            self._run_quiet(["taskkill", "/F", "/IM", name])
            time.sleep(1.5)
        return True

    def _is_running(self, name: str) -> bool:
        out = self._run_quiet(["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"])
        return name.lower() in out.lower()

    def _run_quiet(self, command: list[str]) -> str:
        done = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return done.stdout or ""

    def login(self, wait: float) -> dict[str, str]:
        port_file = self.cookies.profile / "DevToolsActivePort"
        port_file.unlink(missing_ok=True)
        command = [
            find_browser(),
            f"--user-data-dir={self.cookies.profile}",
            "--remote-debugging-port=0",
            "--remote-allow-origins=*",
            "--no-first-run",
            "--no-default-browser-check",
            "https://gemini.google.com/app",
        ]
        if self.is_hidden:
            command[1:1] = ["--headless=new", "--disable-gpu"]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if self.is_hidden else 0
        self.process = subprocess.Popen(command, creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        debug = None
        try:
            debug = Socket(self._get_debugurl(port_file))
            end = time.time() + wait
            last: dict[str, str] = {}
            while time.time() < end:
                last = Cookies.from_list(debug.call("Storage.getCookies").get("cookies") or [])
                if last.get("__Secure-1PSID") and last.get("__Secure-1PSIDTS") and self._is_on_gemini(debug):
                    time.sleep(2)
                    last = Cookies.from_list(debug.call("Storage.getCookies").get("cookies") or [])
                    self.cookies.save(last)
                    return last
                if self.process.poll() is not None:
                    break
                time.sleep(1.5)
            raise LoginError("not logged in to google in the browser window" if not self.is_hidden else "browser login ran out, run: agy web login")
        finally:
            if debug:
                try:
                    debug.call("Browser.close")
                except (LoginError, OSError, ValueError):
                    pass
                debug.close()
            self._stop()

    def _get_debugurl(self, port_file: Path) -> str:
        end = time.time() + 20
        while time.time() < end:
            if port_file.is_file():
                lines = port_file.read_text(encoding="utf-8", errors="replace").split()
                if len(lines) > 1 and lines[0].isdigit():
                    return f"ws://127.0.0.1:{lines[0]}{lines[1]}"
                if lines and lines[0].isdigit():
                    with urllib.request.urlopen(f"http://127.0.0.1:{lines[0]}/json/version", timeout=5) as reply:
                        return str(json.load(reply)["webSocketDebuggerUrl"])
            if self.process and self.process.poll() is not None:
                raise LoginError("browser closed, close other windows that use the agent-setup web profile")
            time.sleep(0.3)
        raise LoginError("browser did not open its debug port")

    def _is_on_gemini(self, debug: Socket) -> bool:
        targets = debug.call("Target.getTargets").get("targetInfos") or []
        return any(str(item.get("url", "")).startswith("https://gemini.google.com/") for item in targets)

    def _stop(self) -> None:
        if not self.process:
            return
        try:
            self.process.wait(8)
        except subprocess.TimeoutExpired:
            self.process.kill()
