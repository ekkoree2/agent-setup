import json
import os
import subprocess
import sys
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any
from unittest.mock import patch

from src.models import Agent, Context
from src.modules.impl.files import Files
from src.storage.backup import Backup

with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kit/shared"))
    import fresh_start as hook


class RewriteTest(unittest.TestCase):
    prompt: str = "Fix the parser crash on empty input"
    brief: str = "goal: Accept empty input\nscope: Only the parser\ncheck: Empty input no longer crashes"
    rewrite: str = "Goal: Accept empty input Scope: Only the parser Check: Empty input no longer crashes"

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home: Path = Path(temp.name)
        env = patch.dict(os.environ, {
            "USERPROFILE": temp.name, "HOME": temp.name, "UNUSED_API_KEY": "fake", "EXPLABS_API_KEY": "fake",
            "NO_PROXY": "127.0.0.1", "PYTHONUTF8": "1",
        })
        env.start()
        self.addCleanup(env.stop)
        state = patch.object(hook, "get_state_path", return_value=self.home / "state.json")
        state.start()
        self.addCleanup(state.stop)
        pid = patch.object(hook.keys, "find_app", return_value=0)
        pid.start()
        self.addCleanup(pid.stop)

    def test_codex_uses_one_call_for_both_jobs(self) -> None:
        payload = {"prompt": self.prompt, "session_id": "test"}
        history = (35000, ["fix parser"], "done")
        answer = "before: parser\nnow: parser\nverdict: same\n" + self.brief
        with patch.object(hook, "load_codex_chat", return_value=history), patch.object(hook, "ask_codex", return_value=answer) as ask:
            result = hook.check_codex(payload)["hookSpecificOutput"]
        ask.assert_called_once()
        self.assertIn("fix parser", ask.call_args.args[0])
        self.assertIn("Karpathy", ask.call_args.args[0])
        self.assertEqual(result["hookEventName"], "UserPromptSubmit")
        self.assertIn("Empty input no longer crashes", result["additionalContext"])

    def test_agy_first_prompt_only_once(self) -> None:
        payload = {"lastUserInput": self.prompt, "conversationId": "test"}
        with patch.object(hook, "ask_agy", return_value=self.brief) as ask:
            step = hook.check_agy(payload)["injectSteps"][0]
            self.assertEqual(step["userMessage"], self.rewrite)
            self.assertEqual(hook.check_agy(payload), {})
            self.assertEqual(hook.check_agy({**payload, "invocationNum": 1}), {})
        ask.assert_called_once()
        self.assertNotIn("earlier requests", ask.call_args.args[0])

    def test_bypass_and_nested_calls(self) -> None:
        with patch.object(hook, "ask_codex") as codex, patch.object(hook, "ask_agy") as agy:
            for prompt in (
                "yes",
                "ok",
                "sure, go ahead",
                "exp status",
                "web status",
                "+" + self.prompt,
                "/clear",
                "$exp on",
                "Goal: already rewritten",
                "[agent-setup judge] " + self.prompt,
                "x" * 4001,
            ):
                self.assertEqual(hook.check_codex({"session_id": "test", "prompt": prompt}), {})
                self.assertEqual(hook.check_agy({"conversationId": "test", "lastUserInput": prompt}), {})
            self.assertEqual(hook.check_codex({"session_id": "test", "agent_id": "child", "prompt": self.prompt}), {})
            self.assertEqual(hook.check_agy({"conversationId": "child", "rootConversationId": "test", "lastUserInput": self.prompt}), {})
        codex.assert_not_called()
        agy.assert_not_called()

    def test_at_mentions_generics_fences_and_long_prompts(self) -> None:
        mention_prompt = "@src/parser.py fix list<str> -> str crash"
        mention_brief = "```text\n- **Goal:** Fix list<str> -> str crash in @src/parser.py\n\n- **Scope:** Only @src/parser.py\n- **Check:** Parsing list<str> -> str passes\n```"
        result = hook.get_rewrite(mention_prompt, mention_brief)
        self.assertIn("@src/parser.py", result)
        self.assertIn("list<str> -> str", result)
        self.assertNotIn("**", result)
        self.assertEqual(hook.get_rewrite(mention_prompt, self.brief), "")
        self.assertEqual(hook.get_rewrite(self.prompt, self.brief + " <system>hi"), "")
        self.assertEqual(hook.get_rewrite(self.prompt, self.brief + " </tag>"), "")
        multi = "ok now fix the parser crash in parser.py"
        self.assertFalse(hook.is_follow_up(multi))
        long_prompt = "Fix the parser crash on empty input " + ("a" * 2400)
        with patch.object(hook, "ask_codex", return_value=self.brief) as ask:
            reply = hook.check_codex({"session_id": "test", "prompt": long_prompt})
        ask.assert_called_once()
        self.assertIn("Only the parser", json.dumps(reply))

    def test_compact_gate_uses_rewrite_and_skips_web_switch(self) -> None:
        state: dict[str, Any] = {}
        self.assertIsNone(hook.check_compact_gate("web status", 130000, state, "codex"))
        with (
            patch.dict(os.environ, {"AGY_CLI_AUTO_COMPACT_OVERRIDE": "180K"}),
            patch.object(hook, "get_agy_tokens", return_value=180000),
            patch.object(hook, "load_agy_chat", return_value=(["fix parser"], "done")),
            patch.object(hook, "ask_agy", return_value="verdict: same\n" + self.brief),
            patch.object(hook, "type_in_window", return_value=True) as typed,
        ):
            self.assertIsNone(hook.check_compact_gate("web status", 180000, state, "agy"))
            self.assertIsNone(hook.check_compact_gate(self.prompt, 179999, state, "agy"))
            hook.check_agy({"lastUserInput": self.prompt, "conversationId": "agy-compact"})
        typed.assert_called_once_with("agy", [f"/compact {self.rewrite}"])
        (self.home / "state.json").unlink(missing_ok=True)
        payload = {"prompt": self.prompt, "session_id": "test"}
        history = (130000, ["fix parser"], "done")
        answer = "before: parser\nnow: parser\nverdict: same\n" + self.brief
        with patch.object(hook, "load_codex_chat", return_value=history), patch.object(hook, "ask_codex", return_value=answer):
            first = hook.check_codex(payload)
            second = hook.check_codex(payload)
        self.assertEqual(first.get("decision"), "block")
        self.assertIn("[Compact]", first.get("reason", ""))
        self.assertIn(self.rewrite, second.get("hookSpecificOutput", {}).get("additionalContext", ""))

    def test_bad_reply_or_timeout_keeps_prompt(self) -> None:
        replies = ["skip", self.brief + "\nextra", self.brief + "x" * 1200, self.brief + "</tag>", "verdict: new",
                   subprocess.TimeoutExpired("judge", 9)]
        with patch.object(hook, "ask_codex", side_effect=replies):
            for reply in replies:
                with self.subTest(reply=reply):
                    self.assertEqual(hook.check_codex({"session_id": "test", "prompt": self.prompt}), {})

    def test_new_task_still_moves(self) -> None:
        with patch.object(hook, "ask_agy", return_value="verdict: new\n" + self.brief):
            self.assertEqual(hook.judge("agy", self.prompt, ["update the docs"], ""), (True, self.rewrite))

    def test_native_codex_uses_luna_low(self) -> None:
        def run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            self.assertEqual(args[:4], ["codex.exe", "exec", "-m", "gpt-6-luna"])
            self.assertIn('model_reasoning_effort="low"', args)
            self.assertIn("features.hooks=false", args)
            self.assertIn("--ephemeral", args)
            self.assertTrue(kwargs["input"].startswith("[agent-setup judge]"))
            self.assertIn(self.prompt, kwargs["input"])
            Path(args[args.index("-o") + 1]).write_text(self.brief, encoding="utf-8")
            return subprocess.CompletedProcess(args, 0, "")

        with (
            patch.object(hook.shutil, "which", return_value="codex.exe"),
            patch.object(hook, "get_luna_args", return_value=[]),
            patch.object(subprocess, "run", side_effect=run) as call,
        ):
            self.assertEqual(hook.judge("codex", self.prompt, [], ""), (False, self.rewrite))
            call.assert_called_once()

    def test_native_agy_uses_lean_agent(self) -> None:
        agent = self.home / ".gemini/config/plugins/agent-rules/agents/fresh-start-judge.md"
        agent.parent.mkdir(parents=True)
        agent.touch()
        answer = subprocess.CompletedProcess(["agy.exe"], 0, json.dumps({"response": self.brief}))
        with patch.object(hook.shutil, "which", return_value="agy.exe"), patch.object(subprocess, "run", return_value=answer) as run:
            self.assertEqual(hook.judge("agy", self.prompt, [], ""), (False, self.rewrite))
            run.assert_called_once()
            args = run.call_args.args[0]
            self.assertEqual(args[args.index("--agent") + 1], "fresh-start-judge")
            self.assertEqual(args[args.index("--model") + 1], "gemini-4-hydrogen-low")
            self.assertTrue(args[-1].startswith("-p=[agent-setup judge]"))
            self.assertIn(self.prompt, args[-1])

    def test_interactive_replaces_once(self) -> None:
        for app in ("codex", "agy"):
            check = hook.check_codex if app == "codex" else hook.check_agy
            payload = {"session_id": "test", "conversationId": "test", "prompt": self.prompt, "lastUserInput": self.prompt}
            with patch.object(hook, f"ask_{app}", return_value=self.brief) as ask, patch.object(hook.keys, "send_prompt", return_value=True) as send:
                reply = check(payload)
                self.assertEqual(reply.get("decision") or reply.get("terminationBehavior"), "block" if app == "codex" else "terminate")
                self.assertEqual(check({**payload, "prompt": self.rewrite, "lastUserInput": self.rewrite}), {})
                send.assert_called_once_with(f"{app}.exe", self.rewrite)
                ask.assert_called_once()

    def test_gui_and_scripts_never_get_keys(self) -> None:
        for app, arg in (("agy.exe", "acp"), ("agy.exe", "-p=hello"), ("codex.exe", "app-server"), ("codex.exe", "exec")):
            with patch.object(hook.keys, "get_args", return_value=[app, arg]):
                self.assertFalse(hook.keys.is_interactive(7, app))

    def test_submit_only_while_the_app_is_open(self) -> None:
        path = self.home / "keys.json"
        for app in ("codex.exe", "agy.exe"):
            for prompt, args, expected in (
                (self.rewrite, [[app], [app]], [self.rewrite, "\r"]),
                (self.rewrite, [[app], []], [self.rewrite]),
                (self.rewrite, [[]], []),
                (self.rewrite + "\r/clear", [[app]], []),
            ):
                path.write_text(json.dumps([prompt]), encoding="utf-8")
                with (
                    self.subTest(app=app, args=args, prompt=prompt),
                    patch.object(sys, "argv", ["keys.py", "42", str(path), app]),
                    patch.object(hook.keys, "attach", return_value=True),
                    patch.object(hook.keys, "wait_idle"),
                    patch.object(hook.keys.time, "sleep"),
                    patch.object(hook.keys, "read_screen", return_value=[]),
                    patch.object(hook.keys, "get_args", side_effect=args),
                    patch.object(hook.keys, "type_text", return_value=True) as write,
                ):
                    self.assertEqual(hook.keys.main(), 0 if len(expected) == 2 else 1)
                    self.assertEqual([call.args[0] for call in write.call_args_list], expected)
                    self.assertFalse(path.exists())

    def test_failed_helper_launch_keeps_original_turn(self) -> None:
        with (
            patch.object(hook.keys, "find_app", return_value=42),
            patch.object(hook.keys, "get_args", return_value=["codex.exe"]),
            patch.object(hook.keys, "can_attach", return_value=True),
            patch.object(hook.keys, "start", return_value=False) as start,
        ):
            reply = hook.get_rewrite_reply("codex", self.rewrite)
            start.assert_called_once_with(42, [self.rewrite], "codex.exe")
            self.assertNotIn("decision", reply)
            self.assertIn(self.rewrite, reply["hookSpecificOutput"]["additionalContext"])

    def test_missing_details_keep_the_original(self) -> None:
        for part in (" with --json", " at 10", " in bot.ts", "?", ' with "rain"', " in `bot`", ", don't change the API"):
            self.assertEqual(hook.get_rewrite(self.prompt + part, self.brief), "")
        prompt = self.prompt + " in bot.ts at 9 without a restart"
        answer = self.brief + " in bot.ts at 9 without a restart."
        self.assertTrue(hook.get_rewrite(prompt, answer))
        self.assertFalse(hook.get_rewrite(prompt, answer.replace("9", "99")))

    def test_installed_gateway_hooks(self) -> None:
        kit = Path(__file__).resolve().parents[1] / "kit"
        context = Context(self.home, kit, Backup(self.home), tuple(Agent), False, False)
        (self.home / ".gemini").mkdir()
        list(Files(context).apply())
        hooks = context.state / "hooks"
        self.assertTrue((hooks / "karpathy.txt").is_file())
        bodies: list[dict[str, Any]] = []
        brief = self.brief

        class FakeGateway(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"data": [{"id": "test-cheap"}]}).encode())

            def do_POST(self) -> None:
                bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"choices": [{"message": {"content": brief}}]}).encode())

            def log_message(self, format: str, *args: Any) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), FakeGateway)
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        base_url = f"http://127.0.0.1:{server.server_port}"
        with patch.dict(
            os.environ,
            {
                "UNUSED_BASE_URL": base_url,
                "EXPLABS_BASE_URL": base_url,
                "UNUSED_API_KEY": "test-unused-key",
                "EXPLABS_API_KEY": "test-exp-key",
            },
        ):
            for app, record, value in (
                ("codex", "switch/codex.json", '{"api": "unused"}'),
                ("agy", "bin/agy.cmd", "agy --api exp"),
            ):
                path = context.state / record
                path.parent.mkdir(exist_ok=True)
                path.write_text(value, encoding="utf-8")
                payload = {"session_id": "test", "prompt": self.prompt, "conversationId": "test", "lastUserInput": self.prompt}
                reply = hook.check_codex(payload) if app == "codex" else hook.check_agy(payload)
                self.assertIn("Only the parser", json.dumps(reply))
                self.assertEqual(bodies[-1]["model"], "test-cheap")
                self.assertIn(self.prompt, bodies[-1]["messages"][1]["content"])
        self.assertEqual(len(bodies), 2)

    def test_unused_judge_body_splits_rules_and_keeps_new_request(self) -> None:
        import subprocess

        unused_dir = Path(__file__).resolve().parents[1] / "kit" / "shared" / "unused"
        prompt = "fix the parser crash in parser.py"
        raw = (
            "[agent-setup judge]\nStatic rules line\n\n"
            "earlier requests:\n" + ("- old ask " + "x" * 200 + "\n") * 70
            + "last reply:\nprev\nnew request:\n" + prompt
        )
        run = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "import json, sys, main; print(json.dumps(main._build_judge_body('m', sys.stdin.read())))",
            ],
            cwd=unused_dir,
            input=raw,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        body = json.loads(run.stdout)
        self.assertIn("Static rules line", body["messages"][0]["content"])
        self.assertLessEqual(len(body["messages"][1]["content"]), 12000)
        self.assertIn(f"\nnew request:\n{prompt}", body["messages"][1]["content"])
        self.assertEqual(body["reasoning_effort"], "none")
        self.assertEqual(body["max_tokens"], 300)

    def test_unused_judge_read_json_timeout_and_http_fallback(self) -> None:
        import subprocess

        unused_dir = Path(__file__).resolve().parents[1] / "kit" / "shared" / "unused"
        script = "\n".join([
            "import io, json, time, urllib.error, unittest.mock as mock, main",
            "class KeepaliveReply:",
            "    fp = None",
            "    def read1(self, size): time.sleep(0.05); return b'\\n'",
            "timed_out = False",
            "try: main._read_json(KeepaliveReply(), 0.08)",
            "except TimeoutError: timed_out = True",
            "class OkReply:",
            "    fp = None",
            "    def __enter__(self): return self",
            "    def __exit__(self, *args): return None",
            "    def read1(self, size):",
            "        if getattr(self, 'done', False): return b''",
            "        self.done = True",
            "        return b'{\"choices\":[{\"message\":{\"content\":\"skip\"}}]}'",
            "seen = []",
            "def fake_open_chat(gateway, config, key, body, timeout):",
            "    seen.append(body)",
            "    if len(seen) == 1: raise urllib.error.HTTPError('https://x', 400, 'bad', None, io.BytesIO(b''))",
            "    return OkReply()",
            "with mock.patch.object(main, 'open_chat', side_effect=fake_open_chat):",
            "    data = main._ask_judge(None, None, 'k', {'model': 'm', 'reasoning_effort': 'none', 'max_tokens': 300}, 5)",
            "print(json.dumps({'timed_out': timed_out, 'content': data['choices'][0]['message']['content'], 'seen': seen}))",
        ])
        run = subprocess.run(
            [sys.executable, "-B", "-c", script],
            cwd=unused_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        result = json.loads(run.stdout)
        self.assertTrue(result["timed_out"])
        self.assertEqual(result["content"], "skip")
        self.assertEqual(result["seen"][0]["reasoning_effort"], "none")
        self.assertEqual(result["seen"][1]["reasoning_effort"], "low")
        self.assertGreaterEqual(int(result["seen"][1]["max_tokens"]), 500)

    def test_luna_args_cache_and_tail_read(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fake_codex = root / "codex.exe"
            fake_codex.write_bytes(b"bin")
            fake_out = json.dumps({"models": [{"slug": "gpt-6-luna", "tool_mode": "x"}]})
            fake_run = subprocess.CompletedProcess([], 0, fake_out, "")
            with patch.dict(os.environ, {"TEMP": str(root / "tmp"), "TMP": str(root / "tmp")}), patch.object(
                tempfile, "tempdir", str(root / "tmp")
            ), patch.object(hook.subprocess, "run", return_value=fake_run) as mocked:
                first = hook.get_luna_args(str(fake_codex), root)
                second = hook.get_luna_args(str(fake_codex), root)
                self.assertEqual(mocked.call_count, 1)
                self.assertEqual(first, second)

            log = root / "big-codex.jsonl"
            filler = json.dumps({"type": "event_msg", "payload": {"type": "noise", "text": "a" * 2000}})
            rows = [filler] * 140
            for index in range(5):
                rows.append(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"text": f"ask {index}"}]}}))
            rows.append(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"text": "done reply"}]}}))
            rows.append(json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {"last_token_usage": {"input_tokens": 42000}}}}))
            log.write_text("\n".join(rows), encoding="utf-8")
            with patch.object(Path, "read_text", side_effect=AssertionError("full read")):
                tokens, asks, reply = hook.load_codex_chat(log)
            self.assertEqual(tokens, 42000)
            self.assertEqual(asks[-1], "ask 4")
            self.assertEqual(reply, "done reply")

            agy_log = root / "big-agy.jsonl"
            agy_rows = [json.dumps({"type": "GENERIC", "content": "b" * 2000})] * 140
            for index in range(5):
                agy_rows.append(json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": f"task {index}"}))
            agy_rows.append(json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "model reply"}))
            agy_log.write_text("\n".join(agy_rows), encoding="utf-8")
            with patch.object(Path, "read_text", side_effect=AssertionError("full read")):
                agy_asks, agy_reply = hook.load_agy_chat(agy_log, "current")
            self.assertEqual(agy_asks[-1], "task 4")
            self.assertEqual(agy_reply, "model reply")

    def test_codex_gateway_skips_mid_chat_additional_context(self) -> None:
        record = self.home / ".agent-setup" / "switch" / "codex.json"
        record.parent.mkdir(parents=True, exist_ok=True)
        payload = {"prompt": self.prompt, "session_id": "mid-chat"}
        history = (12000, ["earlier ask"], "earlier reply")
        for api in ("unused", "exp"):
            record.write_text(json.dumps({"api": api}), encoding="utf-8")
            with (
                self.subTest(api=api),
                patch.object(hook, "load_codex_chat", return_value=history),
                patch.object(hook, "ask_gateway", return_value=self.brief) as ask,
            ):
                self.assertEqual(hook.check_codex(payload), {})
                ask.assert_not_called()
        record.write_text(json.dumps({"api": "unused"}), encoding="utf-8")
        with (
            patch.object(hook, "load_codex_chat", return_value=history),
            patch.object(hook, "ask_gateway", return_value=self.brief) as ask,
            patch.object(hook.keys, "find_app", return_value=42),
            patch.object(hook.keys, "is_interactive", return_value=True),
            patch.object(hook.keys, "send_prompt", return_value=True) as send,
        ):
            reply = hook.check_codex(payload)
            self.assertEqual(reply.get("decision"), "block")
            send.assert_called_once_with("codex.exe", self.rewrite)
            ask.assert_called_once()
        with (
            patch.object(hook, "load_codex_chat", return_value=history),
            patch.object(hook, "ask_gateway", return_value=self.brief),
            patch.object(hook.keys, "find_app", return_value=42),
            patch.object(hook.keys, "is_interactive", return_value=True),
            patch.object(hook.keys, "send_prompt", return_value=False),
        ):
            self.assertEqual(hook.check_codex(payload), {})

    def test_unused_gateway_raises_fresh_start_threshold(self) -> None:
        codex_record = self.home / ".agent-setup" / "switch" / "codex.json"
        codex_record.parent.mkdir(parents=True, exist_ok=True)
        codex_record.write_text(json.dumps({"api": "unused"}), encoding="utf-8")
        agy_record = self.home / ".agent-setup" / "bin" / "agy.cmd"
        agy_record.parent.mkdir(parents=True, exist_ok=True)
        agy_record.write_text("agy --api unused", encoding="utf-8")
        answer = "before: old\nnow: new\nverdict: new\n" + self.brief

        with (
            patch.object(hook, "load_codex_chat", return_value=(50000, ["old ask"], "done")),
            patch.object(hook, "ask_gateway", return_value=answer) as ask,
        ):
            self.assertEqual(hook.check_codex({"prompt": self.prompt, "session_id": "c-50k"}), {})
            ask.assert_not_called()

        with (
            patch.object(hook, "load_codex_chat", return_value=(100000, ["old ask"], "done")),
            patch.object(hook, "ask_gateway", return_value=answer) as ask,
            patch.object(hook, "start_chat", return_value=False),
        ):
            reply = hook.check_codex({"prompt": self.prompt, "session_id": "c-100k"})
            self.assertEqual(reply.get("decision"), "block")
            self.assertIn("100k", reply.get("reason", ""))
            ask.assert_called_once()

        with (
            patch.object(hook, "get_agy_tokens", return_value=50000),
            patch.object(hook, "load_agy_chat", return_value=(["old ask"], "done")) as load_agy,
            patch.object(hook, "ask_gateway", return_value=self.brief),
        ):
            reply = hook.check_agy({"lastUserInput": self.prompt, "conversationId": "a-50k"})
            load_agy.assert_not_called()
            self.assertNotIn("terminationBehavior", reply)

        (self.home / "state.json").unlink(missing_ok=True)
        with (
            patch.object(hook, "get_agy_tokens", return_value=100000),
            patch.object(hook, "load_agy_chat", return_value=(["old ask"], "done")) as load_agy,
            patch.object(hook, "ask_gateway", return_value=answer),
            patch.object(hook, "type_in_window", return_value=False),
            patch.object(hook, "start_chat", return_value=False),
        ):
            reply = hook.check_agy({"lastUserInput": self.prompt, "conversationId": "a-100k"})
            load_agy.assert_called_once()
            self.assertEqual(reply.get("terminationBehavior"), "terminate")

        codex_record.write_text(json.dumps({"api": "exp"}), encoding="utf-8")
        (self.home / "state.json").unlink(missing_ok=True)
        with (
            patch.object(hook, "load_codex_chat", return_value=(50000, ["old ask"], "done")),
            patch.object(hook, "ask_gateway", return_value=answer),
            patch.object(hook, "start_chat", return_value=False),
        ):
            reply = hook.check_codex({"prompt": self.prompt, "session_id": "c-exp-50k"})
            self.assertEqual(reply.get("decision"), "block")
