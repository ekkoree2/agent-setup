import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kit.shared import budget, keys

with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules, budget=budget, keys=keys):
    for name in [name for name in sys.modules if name == "src" or name.startswith("src.")]:
        del sys.modules[name]
    for folder in ("kit/agy/agent-rules", "kit/shared/unused", "kit/shared"):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / folder))
    import fresh_start
    import gui
    from src.chats.impl.agy import AgyChat
    from src.chats.impl.codex import CodexChat
    from src.models import Config, Gateway
    from src.modules.impl.agy import Agy


class GuiTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder: Path = Path(temp.name)

    def use_args(self, *args: str) -> None:
        for name, value in (("find_app", 7), ("get_args", list(args))):
            mock = patch.object(keys, name, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)

    def get_agy(self, *args: str) -> Agy:
        config = Config("http://127.0.0.1:9", "glm", "kimi", 1000, 100, {}, {"glm": "GLM", "kimi": "Kimi"})
        agy = Agy(self.folder, Gateway.UNUSED, config, "key", list(args))
        self.addCleanup(agy.bridge.server_close)
        return agy

    def test_only_a_server_word_of_its_own_means_gui(self) -> None:
        for args, wanted in (
            (["codex.exe", "app-server"], True),
            (["agy.exe", "acp"], True),
            (["agy.exe", "-p=fix the acp server"], False),
            (["acp"], False),
            ([], False),
        ):
            with self.subTest(args=args), patch.object(keys, "get_args", return_value=args):
                self.assertEqual(keys.is_gui(7), wanted)

    def test_keys_are_never_typed_into_a_gui(self) -> None:
        self.use_args("agy.exe", "acp")
        with patch.object(keys, "can_attach", return_value=True), patch.object(keys, "start") as start:
            self.assertFalse(keys.send("agy.exe", ["/clear"]))
        start.assert_not_called()

    def test_codex_block_goes_through_the_model_only_where_blocks_are_hidden(self) -> None:
        for args, is_block in (
            (["C:\\codex.exe"], True),
            (["C:\\openai.chatgpt-26.1\\bin\\codex.exe", "app-server"], True),
            (["C:\\codex.exe", "app-server"], False),
        ):
            with self.subTest(args=args), patch.object(keys, "find_app", return_value=7), patch.object(keys, "get_args", return_value=args):
                reply = gui.get_codex_block("hello")
                self.assertEqual(reply == {"decision": "block", "reason": "hello"}, is_block)
                if not is_block:
                    self.assertIn("---\nhello\n---", reply["hookSpecificOutput"]["additionalContext"])

    def test_new_task_in_a_gui_opens_no_window(self) -> None:
        self.use_args("codex.exe", "app-server")
        with patch.object(fresh_start, "start_chat") as start, patch.object(fresh_start, "type_in_window") as write:
            text = fresh_start.get_move_text("codex", str(self.folder), "new task", 50000)
        start.assert_not_called()
        write.assert_not_called()
        self.assertIn("Open a new chat for it", text)

    def test_switch_words_pass_the_compact_gate(self) -> None:
        self.use_args("codex.exe", "app-server")
        for prompt in ("unused", "exp on", "Unused status", "$unused", "$exp on", "/unused", "/exp status"):
            self.assertIsNone(fresh_start.check_compact_gate(prompt, 130000, {}, "codex"))
        self.assertIn("open a new chat", fresh_start.check_compact_gate("unused code in main", 130000, {}, "codex") or "")

    def test_chat_texts_say_chats_in_a_gui(self) -> None:
        for arg, word in (("app-server", "chats"), ("exec", "windows")):
            with patch.object(keys, "find_app", return_value=7), patch.object(keys, "get_args", return_value=["x.exe", arg]):
                self.assertEqual(CodexChat(self.folder, {}).place, f"new codex {word}")
                self.assertEqual(AgyChat(self.folder, {}).place, f"new agy {word}")

    def test_acp_keeps_user_settings_and_uses_its_own_folder(self) -> None:
        path = self.folder / ".gemini" / "antigravity-cli" / "settings.json"
        path.parent.mkdir(parents=True)
        path.write_text('{"colorScheme": "dark", "model": "mine"}', encoding="utf-8")
        agy = self.get_agy("acp")
        with patch("threading.Thread"):
            command = agy.get_command("agy.exe")
        overlay = path.parent / "unused-gui" / "settings.json"
        data = json.loads(overlay.read_text(encoding="utf-8"))
        self.assertEqual(command, ["agy.exe", "acp", "--cli_dir_name", "unused-gui"])
        self.assertEqual((data["colorScheme"], data["model"]), ("dark", "GLM"))
        agy.restore()
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"colorScheme": "dark", "model": "mine"})

    def test_acp_default_model_is_the_everyday_one(self) -> None:
        for args, wanted in ((["acp"], "glm"), ([], "kimi")):
            agy = self.get_agy(*args)
            self.assertEqual(agy.bridge.get_model("gemini-3.1-pro-high"), wanted)
            self.assertEqual(agy.bridge.get_model("gemini-4-argon-high"), "kimi")

    def test_login_and_help_skip_the_gateway(self) -> None:
        self.assertTrue(Agy.is_local(["acp", "--login"]))
        self.assertTrue(Agy.is_local(["acp", "--help"]))
        self.assertFalse(Agy.is_local(["acp"]))

    def test_codex_bare_pick_switches(self) -> None:
        config = self.folder / ".codex" / "config.toml"
        config.parent.mkdir(parents=True, exist_ok=True)
        log = self.folder / "chat.jsonl"
        for pick, provider, ask, stay in (("unused", "openai", "on", "/standard"), ("own", "unused", "off", "/on-unused"), ("exp", "unused", "on", "/on-unused")):
            settings = {"service_tier": pick, "model_provider_id": provider}
            log.write_text(json.dumps({"payload": {"type": "thread_settings_applied", "thread_settings": settings}}) + "\n", encoding="utf-8")
            for event in ("SessionEnd", "UserPromptSubmit"):
                config.write_text(f'model = "m"\nservice_tier = "{pick}"\n[a]\nb = 1\n', encoding="utf-8")
                chat = CodexChat(self.folder, {"hook_event_name": event, "prompt": "hello", "transcript_path": str(log)})
                with patch.object(chat, "_switch", return_value="ok") as switch:
                    reply = chat.get_reply()
                    again = chat.get_reply()
                switch.assert_called_once()
                self.assertEqual(switch.call_args[0][1], ask)
                self.assertEqual(config.read_text(encoding="utf-8"), 'model = "m"\n[a]\nb = 1\n')
                self.assertEqual(reply == {}, event == "SessionEnd")
                if reply:
                    self.assertIn(stay, reply["reason"])
                    self.assertIn("start it again", again["reason"])
        settings = {"service_tier": "unused", "model_provider_id": "unused"}
        log.write_text(json.dumps({"payload": {"type": "thread_settings_applied", "thread_settings": settings}}), encoding="utf-8")
        config.write_text('service_tier = "default"\n', encoding="utf-8")
        chat = CodexChat(self.folder, {"hook_event_name": "UserPromptSubmit", "prompt": "hello", "transcript_path": str(log)})
        self.assertEqual(chat.get_reply(), {})
        self.assertIn("default", config.read_text(encoding="utf-8"))

    def test_chat_accepts_slash_and_dollar_commands(self) -> None:
        self.use_args("codex.exe", "exec")
        for prompt, ask in (("/unused", ""), ("$unused", ""), ("$exp status", "status"), ("unused", "status")):
            chat = CodexChat(self.folder, {"prompt": prompt})
            with patch.object(chat, "_switch", return_value="ok") as switch:
                reply = chat.get_reply()
            self.assertEqual(reply["decision"], "block")
            self.assertEqual(switch.call_args[0][1], ask)
        bad = CodexChat(self.folder, {"prompt": "$unused maybe"})
        self.assertIn("use $unused, $unused on, $unused off or $unused status", bad.get_reply()["reason"])
        agy = AgyChat(self.folder, {"invocationNum": 0, "lastUserInput": "/exp"})
        with patch.object(agy, "_switch", return_value="ok") as switch:
            reply = agy.get_reply()
        self.assertEqual(reply["terminationBehavior"], "terminate")
        self.assertEqual(switch.call_args[0][1], "")

    def test_successful_switch_schedules_same_chat_reopen(self) -> None:
        setup = self.folder / ".agent-setup" / "setup.json"
        setup.parent.mkdir(parents=True)
        setup.write_text(json.dumps({"python": "py", "main": "main.py"}), encoding="utf-8")
        chat = CodexChat(self.folder, {"session_id": "chat-id"})
        with (
            patch.object(chat, "get_api", side_effect=[None, Gateway.UNUSED]),
            patch.object(chat, "restart", return_value=True) as restart,
            patch("subprocess.run") as run,
        ):
            text = chat._switch(Gateway.UNUSED, "on")
        restart.assert_called_once_with()
        run.assert_called_once()
        self.assertIn("reopening this chat on unused.market", text)
        self.assertIn("if it does not reopen", text)
        self.assertIn("third party", text)

    def test_successful_switch_schedules_same_chat_reopen(self) -> None:
        setup = self.folder / ".agent-setup" / "setup.json"
        setup.parent.mkdir(parents=True)
        setup.write_text(json.dumps({"python": "py", "main": "main.py"}), encoding="utf-8")
        chat = CodexChat(self.folder, {"session_id": "chat-id"})
        with (
            patch.object(chat, "get_api", side_effect=[None, Gateway.UNUSED]),
            patch.object(chat, "restart", return_value=True) as restart,
            patch("subprocess.run") as run,
        ):
            text = chat._switch(Gateway.UNUSED, "on")
        restart.assert_called_once_with()
        run.assert_called_once()
        self.assertIn("reopening this chat on unused.market", text)
        self.assertIn("if it does not reopen", text)
        self.assertIn("third party", text)

    def test_agy_restart_waits_for_its_wrapper_on_path(self) -> None:
        chat = AgyChat(self.folder, {"conversationId": "chat", "rootConversationId": "chat"})
        with patch.dict(os.environ, {"PATH": ""}), patch.object(keys, "restart") as restart:
            self.assertFalse(chat.restart())
        restart.assert_not_called()

    def test_terminal_switch_reopens_the_same_agy_chat(self) -> None:
        self.use_args("agy.exe")
        folder = self.folder / ".agent-setup" / "bin"
        folder.mkdir(parents=True)
        (folder / "agy.cmd").write_text("", encoding="utf-8")
        payload = {"conversationId": "agy-chat", "rootConversationId": "agy-chat", "invocationNum": 0}
        with (
            patch.dict(os.environ, {"PATH": str(folder)}),
            patch.object(keys, "can_attach", return_value=True),
            patch.object(keys, "start", return_value=True) as start,
        ):
            self.assertTrue(AgyChat(self.folder, payload).restart())
            start.assert_called_once_with(7, ["agy-chat"], "restart")

    def test_terminal_switch_opens_a_copy_of_the_codex_chat(self) -> None:
        self.use_args("codex.exe")
        folder = self.folder / ".codex"
        folder.mkdir()
        (folder / "config.toml").write_text('model_provider = "unused"', encoding="utf-8")
        path = folder / "chat.jsonl"
        meta = {"id": "codex-chat", "model_provider": "openai"}
        message = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hello"}]}
        rows = [
            {"timestamp": "2026-01-01T10:00:00Z", "type": "session_meta", "payload": meta},
            {"timestamp": "2026-01-01T10:00:01Z", "type": "response_item", "payload": message},
        ]
        text = "".join(f"{json.dumps(row)}\n" for row in rows)
        path.write_text(text, encoding="utf-8")
        chat = CodexChat(self.folder, {"session_id": "codex-chat", "transcript_path": str(path)})
        with patch.object(keys, "can_attach", return_value=True), patch.object(keys, "start", return_value=True) as start:
            self.assertTrue(chat.restart())
        copy, = folder.glob("rollout-*.jsonl")
        header, item = [json.loads(line) for line in copy.read_text(encoding="utf-8").splitlines()]
        chat_id = header["payload"]["id"]
        self.assertNotEqual(chat_id, "codex-chat")
        self.assertEqual(header["payload"]["model_provider"], "unused")
        self.assertEqual(item["payload"], message)
        self.assertEqual(path.read_text(encoding="utf-8"), text)
        start.assert_called_once_with(7, [chat_id], "restart")

    def test_switch_restart_skips_gui_and_agy_subagents(self) -> None:
        with patch.object(keys, "restart") as restart:
            self.use_args("codex.exe", "app-server")
            self.assertFalse(CodexChat(self.folder, {"session_id": "chat"}).restart())
            self.use_args("agy.exe", "acp")
            self.assertFalse(AgyChat(self.folder, {"conversationId": "chat"}).restart())
            self.use_args("agy.exe")
            chat = AgyChat(self.folder, {"conversationId": "sub", "rootConversationId": "root"})
            self.assertFalse(chat.restart())
        restart.assert_not_called()

    def test_failed_switch_restart_keeps_manual_tip(self) -> None:
        with patch.object(keys, "restart", return_value=False):
            chat = CodexChat(self.folder, {"session_id": "chat"})
            self.assertIn("close codex", chat.get_tip(None, Gateway.UNUSED))

    def test_restart_helper_exits_idle_chat_and_reopens_it(self) -> None:
        path = self.folder / "restart.json"
        path.write_text(json.dumps(["chat-id"]), encoding="utf-8")
        for name in ("codex", "agy"):
            with (
                self.subTest(name=name),
                patch.object(sys, "argv", ["keys.py", "42", str(path), "restart"]),
                patch.object(keys, "attach", return_value=True),
                patch.object(keys, "wait_idle"),
                patch.object(keys.time, "sleep"),
                patch.object(keys, "read_screen", return_value=[]),
                patch.object(keys, "get_args", return_value=[f"C:\\bin\\{name}.exe"]),
                patch.object(keys, "type_text", return_value=True) as write,
                patch.object(keys, "relaunch", return_value=True) as relaunch,
            ):
                path.write_text(json.dumps(["chat-id"]), encoding="utf-8")
                self.assertEqual(keys.main(), 0)
                typed = ["/exit", "\r"] if name == "codex" else ["/exit\r"]
                self.assertEqual([call.args[0] for call in write.call_args_list], typed)
                relaunch.assert_called_once_with(42, name, "chat-id")

    def test_relaunch_waits_for_the_old_process(self) -> None:
        handle = object()
        with (
            patch.object(keys.kernel, "OpenProcess", return_value=handle) as open_process,
            patch.object(keys.kernel, "WaitForSingleObject", return_value=0) as wait,
            patch.object(keys.kernel, "CloseHandle") as close,
            patch.object(keys.time, "sleep"),
            patch.object(keys, "type_text", return_value=True) as write,
        ):
            self.assertTrue(keys.relaunch(42, "codex", "chat-id"))
            open_process.assert_called_once_with(0x100000, False, 42)
            wait.assert_called_once_with(handle, 10000)
            close.assert_called_once_with(handle)
            write.assert_called_once_with('codex --no-daemon resume "chat-id"\r')

    def test_blocked_message_is_sent_once_the_chat_is_open(self) -> None:
        screens = [["Resuming session…", "› Ask Codex to do anything"], ["› Ask Codex to do anything"]]
        with (
            patch.object(keys.time, "sleep"),
            patch.object(keys, "read_screen", side_effect=screens),
            patch.object(keys, "type_text", return_value=True) as write,
        ):
            self.assertTrue(keys.send_after("/a\r\nb"))
        self.assertEqual([call.args[0] for call in write.call_args_list], [" /a\nb", "\r"])

    def test_restart_helper_skips_busy_or_noninteractive_apps(self) -> None:
        path = self.folder / "restart.json"
        for lines, args in (
            (["working, esc to interrupt"], ["codex.exe"]),
            ([], ["codex.exe", "exec"]),
            ([], ["other.exe"]),
        ):
            with (
                self.subTest(lines=lines, args=args),
                patch.object(sys, "argv", ["keys.py", "42", str(path), "restart"]),
                patch.object(keys, "attach", return_value=True),
                patch.object(keys, "wait_idle"),
                patch.object(keys.time, "sleep"),
                patch.object(keys, "read_screen", return_value=lines),
                patch.object(keys, "get_args", return_value=args),
                patch.object(keys, "type_text") as write,
                patch.object(keys, "launch") as launch,
            ):
                path.write_text(json.dumps(["chat-id"]), encoding="utf-8")
                self.assertEqual(keys.main(), 1)
                write.assert_not_called()
                launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
