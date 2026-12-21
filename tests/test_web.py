import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch

from kit.shared import budget, keys

with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules, budget=budget, keys=keys):
    for name in [name for name in sys.modules if name in ("src", "main") or name.startswith("src.")]:
        del sys.modules[name]
    for folder in ("kit/shared", "kit/shared/unused"):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / folder))
    import gui
    import main as unused_main
    from src.chats.impl.agy import AgyChat
    from src.chats.impl.codex import CodexChat
    from src.exceptions import BlockedError, LoginError, QuotaError
    from src.models import Config, Gateway, WebModel
    from src.network.bridge import Bridge
    from src.network.browser import Browser
    from src.network.prompt import get_calls, get_prompt, get_reply
    from src.network.web import Web, get_error, get_texts
    from src.storage.cookies import Cookies


def get_frame(text: str) -> str:
    inner = [None, None, None, None, [["rc_1", [text]]]]
    return f")]}}'\n\n123\n{json.dumps([['wrb.fr', None, json.dumps(inner)]])}\n"


class FakeGoogle(BaseHTTPRequestHandler):
    server: "FakeServer"

    def log_message(self, *arguments: object) -> None:
        pass

    def do_GET(self) -> None:
        if not self.server.is_logged:
            self._send(401, "")
            return
        self._send(200, '<script>{"SNlM0e":"at-token","cfb2h":"bl-1","FdrFJe":"sid-1"}</script>')

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("content-length", 0))).decode("utf-8")
        if "RotateCookies" in self.path:
            self.server.is_logged = self.server.can_rotate
            self.send_response(200 if self.server.can_rotate else 401)
            self.send_header("Set-Cookie", "__Secure-1PSIDTS=fresh; Path=/; Secure; HttpOnly; Priority=HIGH")
            self.end_headers()
            return
        if not self.server.is_logged:
            self._send(401, "")
            return
        form = urllib.parse.parse_qs(body)
        inner: list[Any] = json.loads(json.loads(form["f.req"][0])[1])
        mode: int = inner[79]
        self.server.modes.append(mode)
        self.server.prompts.append(inner[0][0])
        error = self.server.errors.get(mode, 0)
        if error:
            self._send(200, f'[["wrb.fr",null,null,null,null,[3],"type.googleapis.com/assistant.boq.bard.application.BardErrorInfo",[{error}]]]')
            return
        reply = self.server.reply
        self._send(200, get_frame(reply[: len(reply) // 2]) + get_frame(reply))

    def _send(self, code: int, text: str) -> None:
        data = text.encode("utf-8")
        self.send_response(code)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class FakeServer(ThreadingHTTPServer):
    daemon_threads: bool = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), FakeGoogle)
        self.is_logged: bool = True
        self.can_rotate: bool = True
        self.errors: dict[int, int] = {}
        self.modes: list[int] = []
        self.prompts: list[str] = []
        self.reply: str = "hello from gemini web"
        self.url: str = f"http://127.0.0.1:{self.server_address[1]}"


class FakeGateway(BaseHTTPRequestHandler):
    server: "GatewayServer"

    def log_message(self, *arguments: object) -> None:
        pass

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))))
        self.server.models.append(body["model"])
        reply = {"choices": [{"message": {"role": "assistant", "content": "hello from backup"}, "finish_reason": "stop"}]}
        data = json.dumps(reply).encode("utf-8")
        if body.get("stream"):
            chunk = {"choices": [{"index": 0, "delta": {"content": "hello from backup"}, "finish_reason": "stop"}]}
            data = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode("utf-8")
        self.send_response(200)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class GatewayServer(ThreadingHTTPServer):
    daemon_threads: bool = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), FakeGateway)
        self.models: list[str] = []
        self.url: str = f"http://127.0.0.1:{self.server_address[1]}"


def start(server: ThreadingHTTPServer) -> None:
    threading.Thread(target=server.serve_forever, daemon=True).start()


TOOLS: list[dict[str, Any]] = [
    {"type": "function", "function": {"name": "read_file", "description": "read a file", "parameters": {"type": "object"}}}
]


class WebTest(unittest.TestCase):
    def setUp(self) -> None:
        guard = patch.object(Browser, "is_main_open", return_value=False)
        guard.start()
        self.addCleanup(guard.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home: Path = Path(temp.name)
        self.google: FakeServer = FakeServer()
        start(self.google)
        self.addCleanup(self.google.server_close)
        self.addCleanup(self.google.shutdown)
        Cookies(self.home).save({"__Secure-1PSID": "fake-psid", "__Secure-1PSIDTS": "fake-ts"})
        self.config: Config = Config(
            self.google.url, "flash", "pro", 1000, 100, {}, {"pro": "Pro", "thinking": "Thinking", "flash": "Flash"}
        )

    def get_web(self) -> Web:
        web = Web(self.home, self.config)
        web.rotate_url = f"{self.google.url}/RotateCookies"
        return web

    def get_bridge(self, backup: GatewayServer | None) -> Bridge:
        route = None
        if backup:
            route = (Gateway.UNUSED, Config(backup.url, "glm", "kimi", 1000, 100, {}, {"glm": "GLM", "kimi": "Kimi"}), "fake-key")
        bridge = Bridge(Gateway.WEB, self.config, "", False, self.get_web(), route)
        start(bridge)
        self.addCleanup(bridge.server_close)
        self.addCleanup(bridge.shutdown)
        return bridge

    def post(self, bridge: Bridge, model: str, is_stream: bool = False) -> tuple[int, str]:
        action = "streamGenerateContent" if is_stream else "generateContent"
        body = {"contents": [{"role": "user", "parts": [{"text": "hi"}]}]}
        request = urllib.request.Request(
            f"http://127.0.0.1:{bridge.server_address[1]}/v1beta/models/{model}:{action}",
            data=json.dumps(body).encode("utf-8"),
            headers={"x-goog-api-key": bridge.token, "content-type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as reply:
                return reply.status, reply.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode("utf-8")

    def test_reads_the_longest_snapshot_and_error_codes(self) -> None:
        raw = get_frame("hel") + get_frame("hello")
        self.assertEqual(max(get_texts(raw), key=len), "hello")
        self.assertEqual(get_error('"type.googleapis.com/x.BardErrorInfo",[1037]'), 1037)
        self.assertEqual(get_error(raw), 0)

    def test_prompt_keeps_roles_tools_and_results(self) -> None:
        request = {
            "tools": TOOLS,
            "messages": [
                {"role": "system", "content": "be short"},
                {"role": "user", "content": "read a.txt"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "c1", "content": "file text"},
            ],
        }
        prompt = get_prompt(request)
        for part in ("be short", "read a.txt", "read_file", "file text", "tool_calls"):
            self.assertIn(part, prompt)

    def test_tool_calls_are_parsed_and_unknown_tools_dropped(self) -> None:
        text = 'let me look\n```tool_calls\n[{"name": "read_file", "args": {"path": "a.txt"}}, {"name": "rm_rf", "args": {}}]\n```'
        content, calls = get_calls(text, {"read_file"})
        self.assertEqual(content.strip(), "let me look")
        self.assertEqual([call["function"]["name"] for call in calls], ["read_file"])
        self.assertEqual(json.loads(calls[0]["function"]["arguments"]), {"path": "a.txt"})
        reply = get_reply(text, {"tools": TOOLS}, "prompt")
        self.assertEqual(reply["choices"][0]["finish_reason"], "tool_calls")
        plain = get_reply("just text ```json\n{\"a\": 1}\n```", {"tools": TOOLS}, "prompt")
        self.assertFalse(plain["choices"][0]["message"].get("tool_calls"))

    def test_asks_with_tokens_from_the_page(self) -> None:
        web = self.get_web()
        reply, notes = web.ask(WebModel.PRO, {"messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(reply["choices"][0]["message"]["content"], "hello from gemini web")
        self.assertEqual(notes, [])
        self.assertEqual(self.google.modes, [3])
        self.assertEqual(web.tokens["SNlM0e"], "at-token")

    def test_quota_falls_down_the_models_and_remembers(self) -> None:
        self.google.errors = {3: 1037, 2: 1052}
        web = self.get_web()
        reply, notes = web.ask(WebModel.PRO, {"messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(self.google.modes, [3, 2, 1])
        self.assertEqual(notes[-1], "using gemini web flash")
        self.assertTrue(web.quota.is_out("pro") and web.quota.is_out("thinking"))
        self.assertFalse(web.quota.is_out("flash"))
        web.ask(WebModel.PRO, {"messages": [{"role": "user", "content": "again"}]})
        self.assertEqual(self.google.modes, [3, 2, 1, 1])
        self.google.errors = {1: 1037}
        with self.assertRaises(QuotaError):
            web.ask(WebModel.FLASH, {"messages": [{"role": "user", "content": "hi"}]})

    def test_blocked_marks_every_model(self) -> None:
        self.google.errors = {1: 1060}
        web = self.get_web()
        with self.assertRaises(BlockedError):
            web.ask(WebModel.FLASH, {"messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(set(web.quota.get_marks()), {"pro", "thinking", "flash"})

    def test_expired_login_rotates_then_gives_up(self) -> None:
        web = self.get_web()
        self.google.is_logged = False
        web.ask(WebModel.FLASH, {"messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(Cookies(self.home).values["__Secure-1PSIDTS"], "fresh")
        self.google.is_logged = False
        self.google.can_rotate = False
        web.tokens = {}
        with self.assertRaises(LoginError):
            web.ask(WebModel.FLASH, {"messages": [{"role": "user", "content": "hi"}]})
        Cookies(self.home).clear()
        with self.assertRaises(LoginError):
            self.get_web().check()

    def test_bridge_answers_from_web(self) -> None:
        bridge = self.get_bridge(None)
        code, text = self.post(bridge, "gemini-3-pro")
        self.assertEqual(code, 200)
        self.assertIn("hello from gemini web", text)
        self.assertEqual(self.google.modes, [3])
        code, text = self.post(bridge, "gemini-3-flash", True)
        self.assertEqual(code, 200)
        self.assertIn("data:", text)
        self.assertEqual(self.google.modes, [3, 1])

    def test_bridge_falls_back_to_the_backup_gateway(self) -> None:
        backup = GatewayServer()
        start(backup)
        self.addCleanup(backup.server_close)
        self.addCleanup(backup.shutdown)
        self.google.errors = {3: 1037, 2: 1037, 1: 1037}
        bridge = self.get_bridge(backup)
        code, text = self.post(bridge, "gemini-3-pro", True)
        self.assertEqual(code, 200)
        self.assertIn("hello from backup", text)
        self.assertIn("until gemini web is back", text)
        self.assertEqual(backup.models, ["kimi"])

    def test_bridge_without_backup_says_what_to_do(self) -> None:
        self.google.errors = {1: 1037}
        code, text = self.post(self.get_bridge(None), "gemini-3-flash")
        self.assertEqual(code, 429)
        self.assertIn("fall back", text)
        self.google.errors = {}
        self.get_web().quota.clear()
        self.google.is_logged = False
        self.google.can_rotate = False
        code, text = self.post(self.get_bridge(None), "gemini-3-flash")
        self.assertEqual(code, 401)
        self.assertIn("agy web login", text)

    def test_web_command_is_agy_only(self) -> None:
        with patch.object(gui, "is_gui", return_value=False):
            self.assertEqual(CodexChat(self.home, {"prompt": "$web"}).get_reply(), {})
            self.assertTrue(Gateway.WEB.fits("agy"))
            self.assertFalse(Gateway.WEB.fits("codex"))
            self.assertTrue(Gateway.UNUSED.fits("codex"))
            chat = AgyChat(self.home, {"invocationNum": 0, "lastUserInput": "/web maybe"})
            self.assertIn("/web login", json.dumps(chat.get_reply()))

    def test_web_judge_uses_backup_or_web_flash(self) -> None:
        backup = GatewayServer()
        start(backup)
        self.addCleanup(backup.server_close)
        self.addCleanup(backup.shutdown)
        web_config = Config(self.google.url, "flash", "pro", 128000, 65536, {}, {"flash": "Flash"}, "flash", ["unused"])
        backup_config = Config(backup.url, "glm", "kimi", 128000, 16384, {}, {"glm": "GLM"}, "test-judge")
        payload = type("Stdin", (), {"buffer": type("Buf", (), {"read": lambda self: b"fix parser"})()})()

        def make_web(home: Path, config: Config) -> Web:
            web = Web(home, config)
            web.rotate_url = f"{self.google.url}/RotateCookies"
            return web

        with (
            patch.object(unused_main, "load_config", return_value=web_config),
            patch.object(unused_main, "get_backup", return_value=(Gateway.UNUSED, backup_config, "key")),
            patch.object(unused_main.sys, "stdin", payload),
        ):
            self.assertEqual(unused_main.get_verdict(self.home, Gateway.WEB), "hello from backup")
            self.assertEqual(backup.models[-1], "test-judge")

        self.google.reply = "goal: Fix parser\nscope: Parser only\ncheck: Tests pass"
        with (
            patch.object(unused_main, "load_config", return_value=web_config),
            patch.object(unused_main, "get_backup", return_value=None),
            patch.object(unused_main, "Web", side_effect=make_web),
            patch.object(unused_main.sys, "stdin", payload),
        ):
            self.assertIn("Fix parser", unused_main.get_verdict(self.home, Gateway.WEB))
            self.assertEqual(self.google.modes[-1], 1)

        Cookies(self.home).clear()
        with (
            patch.object(unused_main, "load_config", return_value=web_config),
            patch.object(unused_main, "get_backup", return_value=None),
            patch.object(unused_main.sys, "stdin", payload),
        ):
            self.assertEqual(unused_main.get_verdict(self.home, Gateway.WEB), "")


if __name__ == "__main__":
    unittest.main()
