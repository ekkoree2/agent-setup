import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from http.client import HTTPException, HTTPResponse
from pathlib import Path
from typing import Any

from src.exceptions import BlockedError, LoginError, QuotaError, WebError
from src.models import Config, WebModel
from src.network.browser import Browser
from src.network.prompt import get_prompt, get_reply
from src.storage.cookies import Cookies
from src.storage.quota import Quota


def get_texts(raw: str) -> list[str]:
    texts: list[str] = []
    for line in raw.splitlines():
        if '"wrb.fr"' not in line:
            continue
        try:
            frame: list[Any] = json.loads(line)
        except json.JSONDecodeError:
            continue
        for item in frame:
            if not (isinstance(item, list) and len(item) > 2 and item[0] == "wrb.fr" and isinstance(item[2], str)):
                continue
            try:
                inner: list[Any] = json.loads(item[2])
                candidate: list[Any] = inner[4][0]
                text = candidate[1][0]
            except (json.JSONDecodeError, IndexError, TypeError):
                continue
            if isinstance(text, str) and text:
                texts.append(text)
    return texts


def get_error(raw: str) -> int:
    found = re.search(r"BardErrorInfo[^\[\d]{0,12}\[(\d+)", raw)
    return int(found.group(1)) if found else 0


class Web:
    def __init__(self, home: Path, config: Config) -> None:
        self.url: str = config.url.rstrip("/")
        self.rotate_url: str = "https://accounts.google.com/RotateCookies"
        self.cookies: Cookies = Cookies(home)
        self.quota: Quota = Quota(home)
        self.tokens: dict[str, str] = {}
        self.lock: threading.Lock = threading.Lock()
        self.agent: str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

    def ask(self, model: WebModel, request: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        prompt = get_prompt(request)
        notes: list[str] = []
        for pick in model.get_order():
            if self.quota.is_out(pick.key):
                notes.append(f"gemini web {pick.key} is out of quota")
                continue
            try:
                text = self._send(pick, prompt)
            except QuotaError as error:
                self.quota.mark(pick.key, 3600)
                notes.append(str(error))
                continue
            except BlockedError:
                for item in WebModel:
                    self.quota.mark(item.key, 600)
                raise
            if notes:
                notes.append(f"using gemini web {pick.key}")
            return get_reply(text, request, prompt), notes
        raise QuotaError("every gemini web model is out of quota")

    def check(self) -> str:
        if not self.cookies.has_login():
            raise LoginError("not logged in, run: agy web login")
        self._send_with_refresh(lambda: self._load_tokens(True))
        return "gemini web login works"

    def refresh(self) -> None:
        with self.lock:
            self.tokens = {}
            try:
                self._rotate()
                self._load_tokens(True)
                return
            except (WebError, OSError, HTTPException):
                pass
            if Browser.is_main_open():
                fresh = Browser.grab_open()
                if fresh.get("__Secure-1PSID"):
                    self.cookies.save(fresh)
                    self._load_tokens(True)
                    return
            if (self.cookies.profile / "Local State").is_file():
                Browser(self.cookies, True).login(45)
                self._load_tokens(True)
                return
            raise LoginError("gemini web login expired")

    def _send(self, model: WebModel, prompt: str) -> str:
        return self._send_with_refresh(lambda: self._generate(model, prompt))

    def _send_with_refresh(self, action: Callable[[], Any]) -> Any:
        try:
            if not self.tokens:
                with self.lock:
                    self._load_tokens(False)
            return action()
        except LoginError:
            self.refresh()
            return action()

    def _open(self, url: str, data: bytes | None, headers: dict[str, str], timeout: float) -> HTTPResponse:
        if not self.cookies.has_login():
            raise LoginError("not logged in to gemini web")
        wanted = {"User-Agent": self.agent, "Cookie": self.cookies.get_header(), **headers}
        request = urllib.request.Request(url, data=data, headers=wanted)
        try:
            reply: HTTPResponse = urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            self.cookies.add(error.headers.get_all("Set-Cookie") or [])
            if error.code in (401, 403):
                raise LoginError("gemini web login expired") from error
            if error.code == 429:
                raise BlockedError("gemini web is rate limiting this pc for a while") from error
            raise WebError(f"gemini web answered {error.code}") from error
        self.cookies.add(reply.headers.get_all("Set-Cookie") or [])
        return reply

    def _load_tokens(self, is_forced: bool) -> None:
        if self.tokens and not is_forced:
            return
        for attempt in range(4):
            try:
                self.tokens = self._read_tokens()
                return
            except LoginError:
                raise
            except WebError:
                time.sleep(1.5)
        self.tokens = self._read_tokens()

    def _read_tokens(self) -> dict[str, str]:
        with self._open(f"{self.url}/app", None, {}, 30) as reply:
            page = reply.read().decode("utf-8", "replace")
            place = reply.geturl()
        values = {name: re.search(rf'"{name}":\s*"(.*?)"', page) for name in ("SNlM0e", "cfb2h", "FdrFJe")}
        if "accounts.google.com" in place or not values["SNlM0e"]:
            raise LoginError("gemini web login expired")
        return {name: found.group(1) for name, found in values.items() if found}

    def _rotate(self) -> None:
        headers = {"Content-Type": "application/json", "Origin": "https://accounts.google.com"}
        with self._open(self.rotate_url, b'[000,"-0000000000000000000"]', headers, 15) as reply:
            reply.read()

    def _generate(self, model: WebModel, prompt: str) -> str:
        inner: list[Any] = [None] * 102
        inner[0] = [prompt, 0, None, None, None, None, 0]
        inner[1] = ["en"]
        inner[2] = ["", "", "", None, None, None, None, None, None, ""]
        inner[6] = [0]
        inner[7] = 1
        inner[10] = 1
        inner[11] = 0
        inner[17] = [[model.think]]
        inner[18] = 0
        inner[27] = 1
        inner[30] = [4]
        inner[41] = [1]
        inner[45] = 1
        inner[53] = 0
        inner[59] = str(uuid.uuid4())
        inner[61] = []
        inner[68] = 1
        inner[79] = model.mode
        form = {"f.req": json.dumps([None, json.dumps(inner)]), "at": self.tokens.get("SNlM0e", "")}
        query = {"bl": self.tokens.get("cfb2h", ""), "f.sid": self.tokens.get("FdrFJe", ""), "hl": "en"}
        query.update({"_reqid": str(int(time.time() * 1000) % 1000000), "rt": "c"})
        url = f"{self.url}/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?{urllib.parse.urlencode(query)}"
        headers = {
            "Content-Type": "application/x-www-form-urlencoded;charset=utf-8",
            "Origin": "https://gemini.google.com",
            "Referer": "https://gemini.google.com/",
            "X-Same-Domain": "1",
        }
        with self._open(url, urllib.parse.urlencode(form).encode("utf-8"), headers, 600) as reply:
            raw = reply.read().decode("utf-8", "replace")
        code = get_error(raw)
        if code == 1037:
            raise QuotaError(f"gemini web {model.key} is out of quota")
        if code in (1050, 1052):
            raise QuotaError(f"gemini web {model.key} is not open to this account")
        if code == 1060:
            raise BlockedError("gemini web blocked this pc for a while")
        if code:
            raise WebError(f"gemini web error {code}")
        texts = get_texts(raw)
        if texts:
            return max(texts, key=len)
        if "accounts.google.com/servicelogin" in raw.lower():
            raise LoginError("gemini web login expired")
        raise WebError("gemini web sent an empty reply")
