import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules):
    kit = Path(__file__).resolve().parents[1] / "kit"
    sys.path[:0] = [str(kit / "shared"), str(kit / "agy/agent-rules")]
    import budget
    import checks
    import claude_context
    import recall
    import compact_memory
    import read_dedup
    import live_usage


class CompactTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.log = self.root / "transcript.jsonl"
        self.state = self.root / "state.json"
        self.payload = {"cwd": str(self.root), "source": "compact", "transcript_path": str(self.log)}

    def save(self, *rows: dict[str, Any]) -> None:
        self.log.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")

    def check_memory(self, text: str) -> None:
        self.assertIn("[compact-memory]", text)
        self.assertIn("Skip broad scans", text)
        self.assertIn("repeat reads", text)
        self.assertIn("only the lines you need", text)
        self.assertIn("src/app.py (1)", text)
        self.assertIn("load_items", text)
        self.assertNotIn("raw body", text)
        self.assertNotIn("missing.py", text)
        self.assertNotIn("rg --files", text)

    def test_agy_memory_uses_returned_lines_and_matches_parallel_calls(self) -> None:
        self.save(
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Fix the loader"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [
                {"name": "update_steps", "args": {}},
                {"name": "read_file", "args": {"Path": "src/app.py", "EndLine": 200}},
                {"name": "read_file", "args": {"Path": "missing.py"}},
                {"name": "run_command", "args": {"CommandLine": "rg --files"}},
            ]},
            {"type": "GENERIC", "content": "done"},
            {"type": "GENERIC", "content": "Showing lines 1-80 of 500\ndef load_items():\n    return 'raw body'"},
            {"type": "GENERIC", "status": "ERROR", "content": "missing"},
            {"type": "GENERIC", "content": "src/app.py"},
            {"type": "CHECKPOINT", "step_index": 7},
        )
        payload = {"conversationId": "abc", "transcriptPath": str(self.log)}
        with patch.object(compact_memory, "get_state_path", return_value=self.state):
            reply = compact_memory.get_reply(payload)
            self.assertEqual(compact_memory.get_reply(payload), {})
        text = reply["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.check_memory(text)
        self.assertIn("lines 1-80", text)
        self.assertIn("Fix the loader", text)

    def test_agy_keeps_ranges_across_checkpoints_but_allows_edits_and_retry(self) -> None:
        path = self.root / "app.py"
        path.write_text("row\n" * 250, encoding="utf-8")

        def read(step: int, start: int, end: int) -> dict[str, Any]:
            return read_dedup.get_reply(json.dumps({
                "conversationId": "abc",
                "transcriptPath": str(self.log),
                "stepIdx": step,
                "toolCall": {"name": "read_file", "args": {"Path": str(path), "StartLine": start, "EndLine": end}},
            }))

        with patch.object(read_dedup, "get_cache_path", return_value=self.state), patch.object(read_dedup, "budget", None):
            self.save({"type": "USER_INPUT"})
            self.assertEqual(read(1, 1, 110)["decision"], "ask")
            self.save({"type": "CHECKPOINT", "step_index": 220})
            blocked = read(221, 1, 100)
            self.assertEqual(blocked["decision"], "deny")
            self.assertIn("summary", blocked["reason"])
            self.assertEqual(read(222, 1, 100)["decision"], "ask")
            self.assertEqual(read(223, 111, 240)["decision"], "ask")
            self.assertEqual(read(224, 10, 14)["decision"], "ask")
            self.save({"type": "CHECKPOINT", "step_index": 220}, {"type": "CHECKPOINT", "step_index": 450})
            self.assertEqual(read(451, 10, 90)["decision"], "deny")
            path.write_text("changed\n" * 250, encoding="utf-8")
            self.assertEqual(read(452, 1, 110)["decision"], "ask")

    def test_agy_trims_seen_prefix_and_joins_ranges(self) -> None:
        path = self.root / "app.py"
        path.write_text("row\n" * 250, encoding="utf-8")

        def read(step: int, start: int, end: int) -> dict[str, Any]:
            return read_dedup.get_reply(json.dumps({
                "conversationId": "abc", "stepIdx": step,
                "toolCall": {"name": "read_file", "args": {"Path": str(path), "StartLine": start, "EndLine": end}},
            }))

        with patch.object(read_dedup, "get_cache_path", return_value=self.state), patch.object(read_dedup, "budget", None):
            self.assertEqual(read(1, 1, 50), {"decision": "ask"})
            self.assertEqual(read(2, 1, 90)["overwrite"], {"StartLine": 51, "EndLine": 90})
            self.assertEqual(read(3, 1, 90)["decision"], "deny")
            self.assertEqual(read(4, 1, 90), {"decision": "ask"})
            self.assertEqual(read(5, 96, 150), {"decision": "ask"})
            self.assertEqual(read(6, 1, 150)["overwrite"]["StartLine"], 91)

    def test_agy_warns_once_at_limit_without_override(self) -> None:
        raw = json.dumps({"conversationId": "abc", "lastUserInput": "fix"})
        with (
            patch.dict("os.environ", {"AGY_CLI_AUTO_COMPACT_OVERRIDE": ""}),
            patch.object(live_usage, "get_state_path", return_value=self.state),
            patch.object(live_usage, "budget", budget),
            patch.object(budget, "get_agy_tokens", side_effect=[179999, 180000, 186000, 30000, 180000]),
        ):
            self.assertEqual(budget.get_agy_limit(), 180000)
            self.assertEqual([bool(live_usage.get_reply(raw)) for _ in range(5)], [False, True, False, False, True])

    def test_claude_keeps_only_successful_reads_and_public_notes(self) -> None:
        self.save(
            {"type": "assistant", "message": {"content": [
                {"type": "thinking", "thinking": "raw body"},
                {"type": "tool_use", "name": "Read", "id": "a", "input": {"file_path": "src/app.py"}},
                {"type": "tool_use", "name": "Read", "id": "b", "input": {"file_path": "missing.py"}},
                {"type": "tool_use", "name": "Bash", "id": "c", "input": {"command": "rg --files"}},
            ]}},
            {"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "b", "is_error": True, "content": "missing"},
                {"type": "tool_result", "tool_use_id": "a", "content": "   71→def load_items():\n   72→    return 'raw body'"},
                {"type": "tool_result", "tool_use_id": "c", "content": "src/app.py"},
            ]}},
        )
        with patch.object(claude_context, "is_temp", return_value=False):
            text = claude_context.get_claude_reply(self.payload)["hookSpecificOutput"]["additionalContext"]
        self.check_memory(text)
        self.assertIn("lines 71-72", text)

    def test_agy_default_read_warns_only_for_the_seen_prefix_when_caps_change(self) -> None:
        path = self.root / "sample.py"
        path.write_text("row\n" * 800, encoding="utf-8")
        payload = {
            "conversationId": "abc", "transcriptPath": str(self.log),
            "toolCall": {"name": "read_file", "args": {"Path": str(path)}},
        }
        with (
            patch.object(read_dedup, "get_cache_path", return_value=self.state),
            patch.object(read_dedup, "budget", budget),
            patch.object(budget, "get_agy_fill", side_effect=[0.9, 0.1, 0.5]),
            patch.dict("os.environ", {"TOKEN_OPTIMIZER_READ_CAP": "1"}),
        ):
            start = read_dedup.get_reply(json.dumps({**payload, "stepIdx": 1}))
            self.assertEqual(start["overwrite"]["EndLine"], 80)
            self.save({"type": "CHECKPOINT", "step_index": 2})
            denied = read_dedup.get_reply(json.dumps({**payload, "stepIdx": 3}))
            self.assertIn("lines 1-80", denied["reason"])
            retry = read_dedup.get_reply(json.dumps({**payload, "stepIdx": 4}))
            self.assertEqual(retry["overwrite"]["EndLine"], 100)

    def test_codex_recovers_shell_reads_and_progress_across_compacts(self) -> None:
        self.save(
            {"type": "response_item", "payload": {"type": "function_call", "call_id": "a", "name": "exec_command",
                "arguments": json.dumps({"cmd": "Get-Content -LiteralPath 'src/app.py' | Select-Object -First 10"})}},
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "a",
                "output": "Exit code: 0\nOutput:\ndef load_items():\n    return 'raw body'"}},
            {"type": "compacted", "payload": {}},
            {"type": "response_item", "payload": {"type": "custom_tool_call", "call_id": "b",
                "input": 'await tools.exec_command({cmd:"cat missing.py"})'}},
            {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "b", "output": "Exit code: 1"}},
            {"type": "response_item", "payload": {"type": "custom_tool_call", "call_id": "c",
                "input": 'await tools.exec_command({cmd:"rg --files\\nsed -n \'30,60p\' src/test.py"})'}},
            {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "c", "output": "raw body"}},
            {"type": "event_msg", "payload": {"type": "agent_message", "phase": "commentary", "message": "Found a stale cache."}},
            {"type": "compacted", "payload": {}},
        )
        with (
            patch.object(claude_context, "is_temp", return_value=False),
            patch.object(claude_context, "get_context", return_value=""),
            patch.object(claude_context, "get_codex_loaded", return_value=[]),
        ):
            reply = claude_context.get_codex_reply(self.payload)
            self.assertEqual(claude_context.get_codex_reply({**self.payload, "source": "startup"}), {})
        text = reply["hookSpecificOutput"]["additionalContext"]
        self.check_memory(text)
        self.assertIn("Found a stale cache.", text)
        self.assertIn("src/test.py (1)", text)

    def test_codex_matches_direct_and_wrapped_results_by_id(self) -> None:
        self.save(
            {"type": "response_item", "payload": {"type": "function_call", "call_id": "a", "name": "read_file",
                "arguments": json.dumps({"file_path": "src/app.py"})}},
            {"type": "response_item", "payload": {"type": "custom_tool_call", "call_id": "b",
                "input": 'await tools.exec_command({cmd:"cat missing.py"})'}},
            {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "b",
                "output": json.dumps({"exit_code": 1, "output": "def ignored():\n"})}},
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "a",
                "output": json.dumps({"metadata": {"exit_code": 0}, "output": "def load_items():\n    return 'raw body'"})}},
            {"type": "compacted", "payload": {}},
        )
        self.check_memory(recall.get_codex_memory(self.log))

    def test_memory_is_bounded_and_drops_stale_findings_after_edits(self) -> None:
        work = recall.Work()
        for index in range(100):
            work.read(f"app{index}.py", f"class Loader{index}:\n    pass")
        work.edit("app0.py")
        work.run("cat 'src/file one.py' src/two.py")
        work.run("Get-Content -LiteralPath 'src/file one.py','src/two.py'")
        text = "\n".join(work.get_parts())
        self.assertIn("app0.py (1)", text)
        self.assertNotIn("Loader0", text)
        self.assertIn("src/file one.py (2)", text)
        self.assertIn("src/two.py (2)", text)
        self.assertLessEqual(text.count("Loader"), 10)
        self.assertLess(len(text), 3000)

    def test_recall_shortens_repeated_absolute_prefixes(self) -> None:
        home = Path.home()
        repo = home / "Desktop" / "Data" / "projects" / "agent-setup"
        scratch = home / ".gemini" / "antigravity-cli" / "brain" / "demo-id" / "scratch"
        work = recall.Work()
        raw_paths = [
            str(repo / "tests" / "test_one.py"),
            str(repo / "tests" / "test_two.py"),
            str(repo / "kit" / "shared" / "recall.py"),
            str(repo / "kit" / "shared" / "checks.py"),
            str(scratch / "bench_one.py"),
            str(scratch / "bench_two.py"),
        ]
        for path in raw_paths:
            work.read(path, "def fn(): pass")
        work.read("src/app.py", "def load(): pass")
        text = "\n".join(work.get_parts())
        self.assertIn("Paths: [1]=", text)
        self.assertIn("[1]/tests/test_one.py", text)
        self.assertIn("[2]/bench_one.py", text)
        self.assertIn("src/app.py (1)", text)
        self.assertNotIn(str(repo / "tests" / "test_two.py"), text)
        self.assertLess(len(text), sum(len(path) for path in raw_paths) + 300)

    def test_compact_memory_tracks_multi_edit_and_skips_unchanged_log(self) -> None:
        import importlib.util
        import tempfile

        spec = importlib.util.spec_from_file_location(
            "compact_memory_opt", Path(__file__).resolve().parents[1] / "kit/agy/agent-rules/compact_memory.py"
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        parts = mod.get_tool_parts(
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "multi_edit_file", "args": {"Path": "src/widget.py"}}],
                }
            ]
        )
        self.assertIn("src/widget.py (1)", "\n".join(parts))

        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "transcript_full.jsonl"
            log.write_text(json.dumps({"type": "CHECKPOINT", "step_index": 10}) + "\n", encoding="utf-8")
            state_dir = Path(td) / "state"
            real_read = Path.read_text

            def guarded_read(target: Path, *args: Any, **kwargs: Any) -> str:
                if target == log:
                    raise AssertionError("full read")
                return real_read(target, *args, **kwargs)

            with patch.object(mod, "get_state_path", return_value=state_dir / "c.json"):
                first = mod.get_reply({"conversationId": "c", "transcriptPath": str(log)})
                self.assertIn("injectSteps", first)
                with patch.object(Path, "read_text", new=guarded_read):
                    same = mod.get_reply({"conversationId": "c", "transcriptPath": str(log)})
                self.assertEqual(same, {})
                with log.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps({"type": "USER_INPUT", "content": "hi"}) + "\n")
                with patch.object(Path, "read_text", new=guarded_read):
                    appended = mod.get_reply({"conversationId": "c", "transcriptPath": str(log)})
                self.assertEqual(appended, {})

    def test_agy_checks_once_and_matches_batched_results(self) -> None:
        user = {"type": "USER_INPUT", "source": "USER_EXPLICIT"}
        edit = {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "edit_file", "args": {"Path": str(self.root / "app.py")}}]}
        batch = {"type": "PLANNER_RESPONSE", "tool_calls": [
            {"name": "run_command", "args": {"CommandLine": "git status"}},
            {"name": "run_command", "args": {"CommandLine": "py -m unittest"}},
        ]}
        ok = {"type": "GENERIC", "content": "Exit code: 0"}
        fail = {"type": "GENERIC", "content": "Command exited with code 1"}
        payload = {"transcriptPath": str(self.log), "terminationReason": "NO_TOOL_CALL"}
        self.save(user, edit, batch, fail, ok)
        self.assertEqual(checks.check_agy(payload), {})
        self.save(user, edit, batch, ok, fail)
        self.assertIn("failed", checks.check_agy(payload)["reason"])
        self.assertEqual(checks.check_agy({**payload, "continuationActive": True}), {})
        self.assertEqual(checks.check_agy({"transcriptPath": str(self.log)}), {})
        reminder = {"type": "SYSTEM_MESSAGE", "content": "[check-work] run tests"}
        self.save(user, edit, reminder, edit)
        self.assertEqual(checks.check_agy(payload), {})
        self.save(user, edit, reminder, user, edit)
        self.assertEqual(checks.check_agy(payload)["decision"], "continue")

    def test_checks_test_regex_and_codex_tail_scan(self) -> None:
        self.assertTrue(checks.is_check("py parser_test.py"))
        self.assertTrue(checks.is_check("node app.test.mjs"))
        self.assertTrue(checks.is_check("node helper_test.cjs"))
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "codex.jsonl"
            rows = [json.dumps({"type": "event_msg", "payload": {"type": "noise", "text": "z" * 2000}})] * 140
            rows.append(json.dumps({"type": "event_msg", "payload": {"type": "user_message"}}))
            rows.append(
                json.dumps(
                    {
                        "type": "response_item",
                        "payload": {"type": "function_call", "call_id": "1", "input": "apply_patch('app.py')"},
                    }
                )
            )
            log.write_text("\n".join(rows), encoding="utf-8")
            with patch.object(Path, "read_text", side_effect=AssertionError("full read")):
                turn = checks.load_codex_turn(log)
            self.assertIsNotNone(turn)
