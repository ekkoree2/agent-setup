import contextlib
import json
import re
import secrets
import urllib.error
import urllib.request
from http.client import HTTPException, HTTPResponse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from src.exceptions import BlockedError, LoginError, QuotaError, WebError
from src.models import Config, Gateway, WebModel
from src.network.convert import Stream, get_chunk, get_json, to_chat, to_gemini
from src.network.web import Web

Route = tuple[Gateway, Config, str]


def open_chat(gateway: Gateway, config: Config, key: str, body: dict[str, Any], timeout: float) -> HTTPResponse:
    request = urllib.request.Request(
        f"{config.url}/v1/chat/completions",
        data=get_json(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": f"{gateway.key}-bridge",
        },
    )
    return urllib.request.urlopen(request, timeout=timeout)


class Bridge(ThreadingHTTPServer):
    daemon_threads: bool = True

    def __init__(
        self,
        gateway: Gateway,
        config: Config,
        key: str,
        is_gui: bool = False,
        web: Web | None = None,
        backup: Route | None = None,
    ) -> None:
        super().__init__(("127.0.0.1", 0), Relay)
        self.gateway: Gateway = gateway
        self.config: Config = config
        self.key: str = key
        self.web: Web | None = web
        self.backup: Route | None = backup
        self.token: str = secrets.token_hex(24)
        self.smart: str = r"-argon\b" if is_gui else r"-(argon|pro)\b"

    def get_model(self, name: str) -> str:
        if name.startswith("gemini-"):
            return self.config.smart if re.search(self.smart, name) else self.config.model
        picked = name.removeprefix(self.gateway.prefix)
        plain = re.sub(r"-(minimal|low|medium|high|xhigh|max)$", "", picked)
        return next((model for model in (picked, plain) if model in self.config.models), self.config.model)

    def load_reply(self, body: dict[str, Any], route: Route | None = None) -> HTTPResponse:
        gateway, config, key = route or (self.gateway, self.config, self.key)
        return open_chat(gateway, config, key, body, 600)


class Relay(BaseHTTPRequestHandler):
    server: Bridge
    is_streaming: bool = False

    def log_message(self, *arguments: object) -> None:
        pass

    def do_GET(self) -> None:
        if not self._check_token():
            return
        models = [
            {
                "name": f"models/{model}",
                "displayName": label,
                "supportedGenerationMethods": ["generateContent", "streamGenerateContent", "countTokens"],
            }
            for model, label in self.server.config.models.items()
        ]
        self._send(200, {"models": models})

    def do_POST(self) -> None:
        if not self._check_token():
            return
        name, _, action = urlsplit(self.path).path.rsplit("/", 1)[-1].rpartition(":")
        try:
            body: dict[str, Any] = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
            if action == "countTokens":
                self._send(200, {"totalTokens": len(json.dumps(body)) // 4})
            elif action in ("generateContent", "streamGenerateContent") and self.server.web:
                self._ask_web(self.server.web, name, body, action == "streamGenerateContent")
            elif action in ("generateContent", "streamGenerateContent"):
                self._relay(self.server.get_model(name), body, action == "streamGenerateContent")
            else:
                self._fail(404, f"{action or self.path} is not supported")
        except LoginError as error:
            self._fail(401, f"{error}, run: agy web login")
        except (QuotaError, BlockedError) as error:
            self._fail(429, f"{error}, add an unused or exp key to fall back")
        except WebError as error:
            self._fail(502, str(error))
        except urllib.error.HTTPError as error:
            self._fail(error.code, error.read().decode("utf-8", "replace")[:2000])
        except (OSError, HTTPException, ValueError, KeyError, IndexError) as error:
            self._fail(502, f"{self.server.gateway.key} bridge: {error}")

    def _ask_web(self, web: Web, name: str, body: dict[str, Any], is_stream: bool) -> None:
        model = WebModel.from_key(self.server.get_model(name))
        try:
            reply, notes = web.ask(model, to_chat(model.key, body, False, self.server.config.get_output(model.key)))
        except (QuotaError, BlockedError) as error:
            if not self.server.backup:
                raise
            gateway, config, _ = self.server.backup
            if is_stream:
                self._write_note(f"{error}, using {gateway.title} until gemini web is back")
            wanted = config.smart if model is WebModel.PRO else config.model
            self._relay(wanted, body, is_stream, self.server.backup)
            return
        if not is_stream:
            self._send(200, to_gemini(reply))
            return
        for note in notes:
            self._write_note(note)
        self._write(to_gemini(reply))

    def _write_note(self, text: str) -> None:
        self._write(get_chunk([{"text": f"{text}\n", "thought": True}]))

    def _relay(self, model: str, body: dict[str, Any], is_stream: bool, route: Route | None = None) -> None:
        output = (route[1] if route else self.server.config).get_output(model)
        with self.server.load_reply(to_chat(model, body, is_stream, output), route) as reply:
            if not is_stream:
                self._send(200, to_gemini(json.load(reply)))
                return
            stream = Stream()
            for line in reply:
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    break
                for chunk in stream.add(json.loads(data)):
                    self._write(chunk)
            self._write(stream.get_last())

    def _check_token(self) -> bool:
        token = self.headers.get("x-goog-api-key", "")
        if secrets.compare_digest(token.encode("utf-8"), self.server.token.encode("utf-8")):
            return True
        self._fail(401, "wrong local key")
        return False

    def _write(self, chunk: dict[str, Any]) -> None:
        if not self.is_streaming:
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            self.is_streaming = True
        self.wfile.write(f"data: {json.dumps(chunk)}\r\n\r\n".encode("utf-8"))
        self.wfile.flush()

    def _send(self, code: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _fail(self, code: int, message: str) -> None:
        if self.is_streaming:
            return
        status = {400: "INVALID_ARGUMENT", 401: "UNAUTHENTICATED", 429: "RESOURCE_EXHAUSTED"}.get(code, "INTERNAL")
        with contextlib.suppress(OSError):
            self._send(code, {"error": {"code": code, "message": message, "status": status}})
