import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kit.shared import budget, keys

with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules, budget=budget, keys=keys):
    for folder in ("kit/agy/agent-rules", "kit/shared/unused", "kit/shared"):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / folder))
    import fresh_start
    import gui
    from src.chats.impl.agy import AgyChat
    from src.chats.impl.codex import CodexChat
    from src.models import Config, Gateway
    from src.modules.impl.agy import Agy
    import effort_fit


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

    def test_effort_fit_leaves_a_gui_alone(self) -> None:
        self.use_args("agy.exe", "acp")
        picked = ("gemini-4-argon", "low")
        with patch.object(effort_fit, "parse_model", return_value=picked), patch.object(effort_fit, "load_json", return_value={}) as load:
            payload = {"invocationNum": 0, "conversationId": "a", "lastUserInput": "fix the big bug in main", "modelName": "gemini-4-argon-low"}
            self.assertEqual(effort_fit.get_reply(json.dumps(payload)), {})
        load.assert_not_called()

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


if __name__ == "__main__":
    unittest.main()
