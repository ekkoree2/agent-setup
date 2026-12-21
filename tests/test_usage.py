import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from kit.shared import tokens
from kit.shared.unused.src.network.convert import Stream, get_json, to_chat, to_gemini
from src.console.printer import Printer
from src.usage import read_agy, read_claude, read_codex


class UsageTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home: Path = Path(temp.name)

    def save_rows(self, name: str, rows: list[dict[str, Any]]) -> None:
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\n{", encoding="utf-8")

    def test_claude_counts_writes_and_replayed_calls_once(self) -> None:
        usage = {"input_tokens": 10, "cache_creation_input_tokens": 70, "cache_read_input_tokens": 420, "output_tokens": 20}
        call = {"type": "tool_use", "id": "t", "name": "Bash"}
        result = {"type": "tool_result", "tool_use_id": "t", "content": [{"type": "text", "text": "done"}]}
        rows = [{"message": {"id": "m", "usage": usage, "content": [call]}}, {"message": {"content": [result]}}]
        self.save_rows(".claude/projects/test/a.jsonl", rows * 2)
        snap = read_claude(self.home)
        self.assertEqual((snap.calls, snap.input_tokens, snap.cache_writes, snap.cached_tokens), (1, 80, 70, 420))
        self.assertEqual(snap.context_used, 500)
        self.assertEqual(snap.tool_chars, {"Bash": 4})

    def test_claude_counts_compaction_and_helpers_once_and_keeps_parent_context(self) -> None:
        usage = {"input_tokens": 25, "output_tokens": 5, "cache_read_input_tokens": 100}
        extra = {"type": "compaction", "input_tokens": 20, "output_tokens": 10, "cache_read_input_tokens": 500}
        main = {**usage, "iterations": [extra, {"type": "message", **usage}]}
        row = {"requestId": "request", "message": {"model": "main", "usage": main}}
        helper = {"message": {"model": "helper", "id": "h", "usage": {"input_tokens": 9, "output_tokens": 8}}}
        self.save_rows(".claude/projects/test/a.jsonl", [row, row, {**helper, "isSidechain": True}])
        self.save_rows(".claude/projects/test/a/subagents/agent-1.jsonl", [helper])
        snap = read_claude(self.home)
        live = tokens.read_claude(self.home / ".claude/projects/test/a.jsonl")
        self.assertEqual(live, tokens.Totals(600, 54, 23))
        self.assertEqual((snap.calls, snap.context_used, snap.model), (2, 125, "main"))
        with patch("builtins.print") as output:
            Printer().show_usage([snap])
        self.assertTrue(any(live.get_line() in call.args[0] for call in output.call_args_list))

    def test_codex_ignores_rate_only_rows_and_repeated_totals(self) -> None:
        usage = {"input_tokens": 900, "cached_input_tokens": 720, "output_tokens": 50, "reasoning_output_tokens": 30}
        info = {"total_token_usage": usage, "last_token_usage": usage}
        cost = {"type": "event_msg", "payload": {"type": "token_count", "info": info}}
        rate = {"primary": {"used_percent": 25, "window_minutes": 300}}
        rows = [
            {"type": "response_item", "payload": {"type": "function_call", "call_id": "c", "name": "exec_command"}},
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "c", "output": "ok"}},
            cost, cost, {"type": "event_msg", "payload": {"type": "token_count", "info": None, "rate_limits": rate}},
        ]
        self.save_rows(".codex/sessions/a.jsonl", rows)
        snap = read_codex(self.home)
        self.assertEqual((snap.calls, snap.input_tokens, snap.cached_tokens, snap.output_tokens), (1, 180, 720, 50))
        self.assertEqual(snap.limits, [("5h", 75.0, 0)])
        self.assertEqual(snap.tool_chars, {"exec_command": 2})

    def test_codex_keeps_cumulative_counts_after_partial_event(self) -> None:
        usage = {"input_tokens": 5345, "cached_input_tokens": 3000, "total_tokens": 5468, "cache_write_input_tokens": 40}
        rows = [
            {"type": "event_msg", "payload": {"type": "token_count", "info": info}}
            for info in ({"total_token_usage": usage}, {"total_token_usage": {}, "last_token_usage": {"input_tokens": 2}})
        ]
        self.save_rows(".codex/sessions/a.jsonl", rows)
        snap = read_codex(self.home)
        self.assertEqual((snap.input_tokens, snap.cached_tokens, snap.output_tokens, snap.cache_writes), (2345, 3000, 123, 40))
        self.assertEqual(tokens.read_codex(self.home / ".codex/sessions/a.jsonl"), tokens.Totals(3000, 2345, 123))

    def test_agy_skips_empty_generation_and_matches_tool_order(self) -> None:
        plugin = self.home / ".gemini/config/plugins/token-optimizer"
        plugin.mkdir(parents=True)
        (plugin / "antigravity_proto.py").touch()
        folder = self.home / ".gemini/antigravity-cli/conversations"
        folder.mkdir(parents=True)
        with closing(sqlite3.connect(folder / "test.db")) as db:
            db.execute("create table gen_metadata (idx integer, data blob)")
            for idx, row in enumerate([{"input_tokens": 20, "cache_read_tokens": 90}, {"estimated_tokens_used": 120}]):
                db.execute("insert into gen_metadata values (?, ?)", (idx, json.dumps(row)))
            db.commit()
        self.save_rows(".gemini/antigravity-cli/brain/test/.system_generated/logs/transcript_full.jsonl", [
            {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file"}, {"name": "run_command"}]},
            {"type": "GENERIC", "content": "a file"}, {"type": "GENERIC", "content": "ok"},
        ])
        with patch.dict(sys.modules, antigravity_proto=SimpleNamespace(decode_generation=json.loads)), patch.object(sys, "path", sys.path.copy()):
            snap = read_agy(self.home)
        self.assertEqual((snap.calls, snap.context_used, snap.cached_tokens), (1, 110, 90))
        self.assertEqual(snap.tool_chars, {"read_file": 6, "run_command": 2})
        checkpoint = {"input_tokens": 70, "cache_read_tokens": 900, "output_tokens": 60, "thinking_tokens": 20}
        with (
            patch.dict(sys.modules, antigravity_proto=SimpleNamespace(decode_generation=json.loads)),
            patch.object(sys, "path", sys.path.copy()),
            patch("src.usage.get_agy_checkpoints", return_value=[checkpoint]),
        ):
            snap = read_agy(self.home)
        self.assertEqual((snap.calls, snap.context_used, snap.cached_tokens), (2, 110, 990))
        self.assertEqual((snap.input_tokens, snap.output_tokens, snap.thinking_tokens), (90, 60, 20))


class CacheTest(unittest.TestCase):
    def test_bridge_keeps_prefix_when_order_changes(self) -> None:
        def build(names: list[str], fields: dict[str, int]) -> dict[str, Any]:
            return to_chat("sample", {
                "tools": [{"functionDeclarations": [{"name": name} for name in names]}],
                "contents": [
                    {"role": "user", "parts": [{"text": "start"}]},
                    {"role": "model", "parts": [{"functionCall": {"name": "read", "args": fields}}]},
                    {"role": "user", "parts": [{"functionResponse": {"name": "read", "response": fields}}]},
                ],
            }, True, 500)

        first = build(["write", "read"], {"a": 1, "b": 2})
        second = build(["read", "write"], {"b": 2, "a": 1})
        self.assertEqual(get_json(first), get_json(second))
        self.assertEqual(json.loads(first["messages"][-1]["content"]), {"a": 1, "b": 2})

    def test_gateway_keeps_cache_counts_in_both_modes(self) -> None:
        usage = {"prompt_tokens": 5000, "prompt_tokens_details": {"cached_tokens": 3000}, "completion_tokens": 30}
        reply = {"choices": [{"finish_reason": "stop", "message": {"content": "done"}}], "usage": usage}
        stream = Stream()
        stream.add(reply)
        for result in [to_gemini(reply), stream.get_last()]:
            meta = result["usageMetadata"]
            self.assertEqual((meta["promptTokenCount"], meta["cachedContentTokenCount"]), (5000, 3000))
            self.assertEqual(meta["totalTokenCount"], 5030)

    def test_gateway_keeps_split_usage_and_counts_reasoning_once(self) -> None:
        first = {"prompt_tokens": 5345, "prompt_tokens_details": {"cached_tokens": 3000}}
        last = {"completion_tokens": 123, "completion_tokens_details": {"reasoning_tokens": 45}, "total_tokens": 5468}
        stream = Stream()
        stream.add({"choices": [{"finish_reason": "stop"}], "usage": first})
        stream.add({"choices": [], "usage": {"prompt_tokens_details": {"audio_tokens": 0}, **last}})
        stream.add({"choices": [], "usage": last})
        reply = to_gemini({"choices": [{"message": {"content": "hi"}}], "usage": {**first, **last}})
        self.assertEqual(stream.get_last()["usageMetadata"], reply["usageMetadata"])
        self.assertEqual(reply["usageMetadata"], {
            "promptTokenCount": 5345, "cachedContentTokenCount": 3000, "totalTokenCount": 5468,
            "candidatesTokenCount": 78, "thoughtsTokenCount": 45,
        })

    def test_gateway_recovers_one_missing_count_from_total(self) -> None:
        for field in ({"prompt_tokens": 5345}, {"completion_tokens": 123}):
            reply = to_gemini({"choices": [{}], "usage": {**field, "total_tokens": 5468}})
            meta = reply["usageMetadata"]
            self.assertEqual((meta["promptTokenCount"], meta["candidatesTokenCount"]), (5345, 123))
