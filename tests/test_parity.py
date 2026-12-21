import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from src.models import Agent, Context
from src.modules.impl.agy import Agy
from src.modules.impl.codex import Codex
from src.modules.impl.files import Files
from src.storage.backup import Backup

with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules):
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "kit/shared"))
    sys.path.insert(0, str(root / "kit/agy/agent-rules"))
    import checks
    import claude_context
    import context_data
    import read_dedup
    import recall
    import subagent_model


class ParityTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root: Path = Path(temp.name)
        self.repo: Path = self.root / "repo"
        self.repo.mkdir()

    def test_always_on_karpathy_present_for_all_tools(self) -> None:
        with patch.object(claude_context, "is_temp", return_value=False):
            claude_out = claude_context.get_claude_reply({"cwd": str(self.repo)})
            codex_out = claude_context.get_codex_reply({"cwd": str(self.repo)})
            with patch.object(claude_context, "should_agy_inject", return_value=True):
                agy_out = claude_context.get_agy_reply({"conversationId": "c1", "workspacePaths": [str(self.repo)]})
        for name, text in (
            ("claude", claude_out["hookSpecificOutput"]["additionalContext"]),
            ("codex", codex_out["hookSpecificOutput"]["additionalContext"]),
            ("agy", agy_out["injectSteps"][0]["systemMessage"]["systemMessage"]),
        ):
            with self.subTest(tool=name):
                self.assertIn("Karpathy coding principles (always on)", text)
                self.assertIn("Think first", text)
                self.assertIn("Surgical edits", text)

    def test_agy_blocks_secret_file_reads(self) -> None:
        for path in (
            self.repo / ".env",
            self.repo / "sub" / ".env",
            self.repo / "secrets" / "api.key",
            self.repo / ".secrets" / "token.txt",
        ):
            payload = json.dumps({"toolCall": {"name": "read_file", "args": {"Path": str(path)}}})
            reply = read_dedup.get_reply(payload)
            self.assertEqual(reply["decision"], "deny", str(path))

        for path in (self.repo / ".env.example", self.repo / "src" / "secrets.py"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("KEY=value\n", encoding="utf-8")
            payload = json.dumps(
                {
                    "toolCall": {"name": "read_file", "args": {"Path": str(path)}},
                    "conversationId": "c1",
                    "stepIdx": 1,
                }
            )
            reply = read_dedup.get_reply(payload)
            self.assertNotEqual(reply.get("decision"), "deny", str(path))

    def test_claude_post_compact_memory(self) -> None:
        log = self.root / "chat.jsonl"
        rows: list[dict[str, Any]] = [
            {
                "type": "assistant",
                "isSidechain": True,
                "message": {"content": [{"type": "text", "text": "ignore sidechain"}]},
            },
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "tool_use", "name": "Read", "input": {"file_path": "src/app.py"}},
                        {"type": "tool_use", "name": "Edit", "input": {"file_path": "src/parser.py"}},
                        {"type": "tool_use", "name": "Bash", "input": {"command": "py -B -m unittest discover -s tests"}},
                        {"type": "text", "text": "Fixed the parser bug."},
                    ]
                },
            },
        ]
        log.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
        memory = recall.get_claude_memory(log)
        self.assertIn("[compact-memory]", memory)
        self.assertIn("src/parser.py (1)", memory)
        self.assertIn("src/app.py (1)", memory)
        self.assertIn("py -B -m unittest discover -s tests", memory)
        self.assertIn("Fixed the parser bug.", memory)
        self.assertNotIn("ignore sidechain", memory)

        with patch.object(claude_context, "is_temp", return_value=False):
            compact = claude_context.get_claude_reply({"cwd": str(self.repo), "source": "compact", "transcript_path": str(log)})
            startup = claude_context.get_claude_reply({"cwd": str(self.repo), "source": "startup", "transcript_path": str(log)})
        self.assertIn("[compact-memory]", compact["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn("[compact-memory]", startup["hookSpecificOutput"]["additionalContext"])

    def test_checks_uses_py_on_windows_and_detects_pytest_vs_unittest(self) -> None:
        (self.repo / "main.py").write_text("print('hi')\n", encoding="utf-8")
        (self.repo / "tests").mkdir()
        target = str(self.repo / "main.py")

        with patch.object(checks, "is_windows", return_value=True):
            self.assertEqual(checks.find_check([target])[0], "py -B -m unittest discover -s tests")
        with patch.object(checks, "is_windows", return_value=False):
            self.assertEqual(checks.find_check([target])[0], "python -m unittest discover -s tests")

        (self.repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
        with patch.object(checks, "is_windows", return_value=True):
            self.assertEqual(checks.find_check([target])[0], "py -B -m pytest -q -x")

        loose = self.root / "loose.py"
        loose.write_text("x = 1\n", encoding="utf-8")
        with patch.object(checks, "is_windows", return_value=True):
            self.assertEqual(checks.find_check([str(loose)])[0], f'py -B -m py_compile "{loose}"')

    def test_agy_subagent_routes_advisor_to_pro(self) -> None:
        self.assertEqual(subagent_model.pick_model("advisor", "Advisor", "review race condition"), "pro")
        self.assertEqual(subagent_model.pick_model("research", "Lookup", "find where foo is defined"), "flash_lite")
        self.assertEqual(subagent_model.pick_model("research", "Audit", "audit architecture across files"), "flash")
        payload = json.dumps(
            {
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {"TypeName": "advisor", "Role": "Advisor", "Prompt": "check locking"},
                }
            }
        )
        reply = subagent_model.get_reply(payload)
        args = reply["overwrite"]
        self.assertEqual(args["Model"], "pro")
        self.assertIn("[Budget:", args["Prompt"])

    def test_agy_subagent_skips_flash_on_gateway(self) -> None:
        for base_url in ("http://127.0.0.1:54321", "http://localhost:54321", "http://[::1]:54321"):
            with patch.dict("os.environ", {"GOOGLE_GEMINI_BASE_URL": base_url}):
                unset_reply = subagent_model.get_reply(
                    json.dumps({"toolCall": {"name": "invoke_subagent", "args": {"TypeName": "research", "Role": "Lookup", "Prompt": "find where foo is defined"}}})
                )
                self.assertNotIn("Model", unset_reply["overwrite"])
                self.assertIn("[Budget:", unset_reply["overwrite"]["Prompt"])
                for model in ("flash", "flash_lite"):
                    explicit_reply = subagent_model.get_reply(
                        json.dumps({"toolCall": {"name": "invoke_subagent", "args": {"TypeName": "research", "Role": "Audit", "Model": model, "Prompt": "audit architecture"}}})
                    )
                    self.assertEqual(explicit_reply["overwrite"]["Model"], "inherit")
                advisor_reply = subagent_model.get_reply(
                    json.dumps({"toolCall": {"name": "invoke_subagent", "args": {"TypeName": "advisor", "Role": "Advisor", "Prompt": "check locking"}}})
                )
                self.assertEqual(advisor_reply["overwrite"]["Model"], "pro")
                batch_reply = subagent_model.get_reply(
                    json.dumps(
                        {
                            "toolCall": {
                                "name": "invoke_subagent",
                                "args": {
                                    "Subagents": [
                                        {"TypeName": "research", "Role": "Lookup", "Prompt": "find foo"},
                                        {"TypeName": "research", "Role": "Audit", "Model": "flash", "Prompt": "audit files"},
                                        {"TypeName": "advisor", "Role": "Advisor", "Prompt": "review race"},
                                    ]
                                },
                            }
                        }
                    )
                )
                items = batch_reply["overwrite"]["Subagents"]
                self.assertNotIn("Model", items[0])
                self.assertEqual(items[1]["Model"], "inherit")
                self.assertEqual(items[2]["Model"], "pro")
        for base_url in ("", "https://generativelanguage.googleapis.com"):
            with patch.dict("os.environ", {"GOOGLE_GEMINI_BASE_URL": base_url}):
                lite_reply = subagent_model.get_reply(
                    json.dumps({"toolCall": {"name": "invoke_subagent", "args": {"TypeName": "research", "Role": "Lookup", "Prompt": "find where foo is defined"}}})
                )
                self.assertEqual(lite_reply["overwrite"]["Model"], "flash_lite")
                full_reply = subagent_model.get_reply(
                    json.dumps({"toolCall": {"name": "invoke_subagent", "args": {"TypeName": "research", "Role": "Audit", "Prompt": "audit architecture across files"}}})
                )
                self.assertEqual(full_reply["overwrite"]["Model"], "flash")

    def test_agy_moves_old_limit_and_keeps_model_and_custom_limits(self) -> None:
        kit = Path(__file__).resolve().parents[1] / "kit"
        agy = Agy(Context(self.root, kit, Backup(self.root), (Agent.AGY,), False, False))
        path = self.root / ".gemini/antigravity-cli/settings.json"
        path.parent.mkdir(parents=True)
        model = {"model": "Gemini Helium (XHigh)"}
        path.write_text(json.dumps(model), encoding="utf-8")
        with (
            patch("src.modules.impl.agy.get_env", side_effect=["120K", "160K", "180K"]),
            patch("src.modules.impl.agy.set_env") as save,
        ):
            list(agy._set_settings())
            for _ in range(3):
                list(agy._set_env())
            save.assert_called_once_with("AGY_CLI_AUTO_COMPACT_OVERRIDE", "180K", False)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), model)

    def test_codex_updates_the_tool_limit_once_and_keeps_other_settings(self) -> None:
        kit = Path(__file__).resolve().parents[1] / "kit"
        codex = Codex(Context(self.root, kit, Backup(self.root), (Agent.CODEX,), False, False))
        path = self.root / ".codex/config.toml"
        path.parent.mkdir()
        path.write_text('tool_output_token_limit = 1200\nmodel = "local-test"\n', encoding="utf-8")
        list(codex._set_config())
        config = path.read_text(encoding="utf-8")
        self.assertIn("tool_output_token_limit = 1000", config)
        self.assertIn('model = "local-test"', config)
        list(codex._set_config())
        self.assertEqual(path.read_text(encoding="utf-8"), config)

    def test_files_install_parity_artifacts(self) -> None:
        kit = Path(__file__).resolve().parents[1] / "kit"
        for sub in (".claude", ".codex", ".gemini"):
            (self.root / sub).mkdir()
        all_context = Context(self.root, kit, Backup(self.root), tuple(Agent), False, False)
        list(Files(all_context).apply())
        self.assertTrue((self.root / ".claude/agents/advisor.md").is_file())
        self.assertTrue((self.root / ".codex/agents/advisor.toml").is_file())
        self.assertTrue((self.root / ".gemini/config/plugins/agent-rules/agents/advisor.md").is_file())
        self.assertTrue((self.root / ".agent-setup/hooks/karpathy.txt").is_file())

        claude_home = self.root / "claude-only"
        claude_home.mkdir()
        claude_context_only = Context(claude_home, kit, Backup(claude_home), (Agent.CLAUDE,), False, False)
        list(Files(claude_context_only).apply())
        for name in ("recall.py", "budget.py", "checks.py", "karpathy.txt", "claude_context.py", "context_data.py"):
            self.assertTrue((claude_home / ".agent-setup/hooks" / name).is_file(), name)

    def test_context_style_empty_langs_and_codex_slice_tip(self) -> None:
        all_style = context_data.get_style(None)
        empty_style = context_data.get_style([])
        self.assertIn("Karpathy coding principles (always on)", empty_style)
        self.assertNotIn("Python\n", empty_style)
        self.assertIn("Python\n", all_style)
        self.assertLess(len(empty_style), len(all_style))

        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "codex.jsonl"
            filler = json.dumps({"type": "event_msg", "payload": {"type": "noise", "text": "x" * 2000}})
            rows = [json.dumps({"type": "event_msg", "payload": {"type": "compacted"}})] + [filler] * 140
            rows.append(json.dumps({"type": "event_msg", "payload": {"type": "note", "text": "[claude-context]"}}))
            log.write_text("\n".join(rows), encoding="utf-8")
            self.assertTrue(claude_context.has_codex_context(str(log)))
            with patch.object(claude_context, "is_temp", return_value=False), patch.object(
                claude_context, "get_context", return_value="base context"
            ):
                reply = claude_context.get_codex_reply({"cwd": td, "transcript_path": str(log), "source": "compact"})
            self.assertIn("Get-Content", reply["hookSpecificOutput"]["additionalContext"])

    def test_codex_skips_native_skills_and_context_stays_compact(self) -> None:
        (self.repo / "app.py").write_text("x = 1\n", encoding="utf-8")
        for skill in ("shared-skill", "claude-only"):
            path = self.root / ".claude" / "skills" / skill / "SKILL.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"---\ndescription: {skill} help\n---\n", encoding="utf-8")
        native = self.root / ".codex" / "skills" / "shared-skill" / "SKILL.md"
        native.parent.mkdir(parents=True, exist_ok=True)
        native.write_text("---\ndescription: native\n---\n", encoding="utf-8")
        with (
            patch.object(claude_context, "is_temp", return_value=False),
            patch.object(Path, "home", return_value=self.root),
            patch.dict("os.environ", {"CLAUDE_CONFIG_DIR": str(self.root / ".claude")}),
        ):
            reply = claude_context.get_codex_reply({"cwd": str(self.repo)})
        text = reply["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn("shared-skill", text)
        self.assertIn("claude-only", text)
        self.assertLess(len(claude_context.get_base(self.repo)), 2200)
        self.assertLess(len(claude_context.get_base(Path(__file__).resolve().parents[1])), 4500)
