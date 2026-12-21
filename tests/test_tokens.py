import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.usage import read_agy

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kit" / "shared"))
import checks
import tokens


def get_number(value: int) -> bytes:
    parts = bytearray()
    while value > 127:
        parts.append(value & 127 | 128)
        value >>= 7
    return bytes([*parts, value])


def get_blob(new: int, out: int, cached: int, checkpoint: bool = False) -> bytes:
    usage = b"".join(get_number(key << 3) + get_number(value) for key, value in ((2, new), (3, out), (5, cached), (9, out // 2)))
    if checkpoint:
        return get_number(9 << 3 | 2) + get_number(len(usage)) + usage
    inner = get_number(4 << 3 | 2) + get_number(len(usage)) + usage
    return get_number(1 << 3 | 2) + get_number(len(inner)) + inner


class TokensTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder: Path = Path(temp.name)

    def save_chat(self, name: str, calls: list[tuple[int, int, int]]) -> None:
        path = self.folder / "conversations" / f"{name}.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("CREATE TABLE gen_metadata (idx INTEGER, data BLOB)")
            conn.executemany("INSERT INTO gen_metadata VALUES (?, ?)", [(idx, get_blob(*call)) for idx, call in enumerate(calls)])

    def test_line_shows_exact_input_including_cache(self) -> None:
        self.assertEqual(tokens.Totals(6_400_019, 22_400, 999).get_line(), "6,423,418 total · 6,422,419 in (6,400,019 cached) · 999 out")

    def test_agy_adds_calls_and_helpers(self) -> None:
        self.save_chat("main", [(1000, 20, 5000), (300, 10, 6000)])
        self.save_chat("helper", [(7, 8, 9)])
        self.save_chat("other", [(999, 999, 999)])
        with closing(sqlite3.connect(self.folder / "conversation_summaries.db")) as conn, conn:
            conn.execute("CREATE TABLE conversation_parents (conversation_id TEXT, parent_id TEXT)")
            conn.execute("INSERT INTO conversation_parents VALUES ('helper', 'main')")
        self.assertEqual(tokens.read_agy(self.folder, "main"), tokens.Totals(11_009, 1307, 38))
        self.assertEqual(tokens.read_agy(self.folder, "missing"), tokens.Totals())

    def test_agy_counts_only_checkpoints_from_steps(self) -> None:
        self.save_chat("main", [(100, 20, 500)])
        db = self.folder / "conversations" / "main.db"
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("CREATE TABLE steps (step_type INTEGER, metadata BLOB)")
            conn.executemany("INSERT INTO steps VALUES (?, ?)", [
                (15, get_blob(100, 20, 500, True)),
                (23, get_blob(8000, 6200, 120000, True)),
                (23, b"\x80"), (23, None), (23, b""),
            ])
        self.assertEqual(tokens.read_agy(self.folder, "main"), tokens.Totals(120500, 8100, 6220))
        self.assertEqual(tokens.get_agy_checkpoints(db)[0]["thinking_tokens"], 3100)

    def test_agy_report_recovers_rejected_calls_and_follows_helper_to_parent(self) -> None:
        home = self.folder
        self.folder = home / ".gemini/antigravity-cli"
        self.save_chat("main", [(2345, 123, 3000)])
        self.save_chat("helper", [(9, 8, 7)])
        with closing(sqlite3.connect(self.folder / "conversation_summaries.db")) as conn, conn:
            conn.execute("CREATE TABLE conversation_parents (conversation_id TEXT, parent_id TEXT)")
            conn.execute("INSERT INTO conversation_parents VALUES ('helper', 'main')")
        plugin = home / ".gemini/config/plugins/token-optimizer"
        plugin.mkdir(parents=True)
        (plugin / "antigravity_proto.py").touch()
        with patch.dict(sys.modules, antigravity_proto=SimpleNamespace(decode_generation=lambda blob: None)), patch.object(sys, "path", sys.path.copy()):
            snap = read_agy(home)
        self.assertEqual((snap.calls, snap.context_used), (2, 5345))
        self.assertEqual((snap.input_tokens, snap.cached_tokens, snap.output_tokens), (2354, 3007, 131))

    def test_claude_counts_a_call_once(self) -> None:
        def get_line(name: str, out: int) -> str:
            usage = {"input_tokens": 1, "cache_creation_input_tokens": 10, "cache_read_input_tokens": 100, "output_tokens": out}
            return json.dumps({"type": "assistant", "message": {"id": name, "usage": usage}}) + "\n"

        log = self.folder / "chat.jsonl"
        log.write_text(get_line("a", 5) * 2 + "broken\n" + get_line("b", 6), encoding="utf-8")
        helper = self.folder / "chat" / "subagents" / "agent-1.jsonl"
        helper.parent.mkdir(parents=True)
        helper.write_text(get_line("c", 7), encoding="utf-8")
        self.assertEqual(tokens.read_claude(log), tokens.Totals(300, 33, 18))

    def test_codex_line_at_turn_end(self) -> None:
        log = self.folder / "rollout.jsonl"
        rows = [
            {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": amount, "cached_input_tokens": 3000, "output_tokens": 40}}}}
            for amount in (4000, 25_000)
        ]
        rows.append({"type": "event_msg", "payload": {"type": "token_count", "info": None}})
        log.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
        line = {"systemMessage": "Tokens this chat: 25,040 total · 25,000 in (3,000 cached) · 40 out"}
        self.assertEqual(checks.check_codex({"transcript_path": str(log)}), line)
        self.assertEqual(checks.check_codex({"transcript_path": str(log), "stop_hook_active": True}), line)
        self.assertEqual(checks.check_codex({"transcript_path": str(log), "agent_id": "x"}), {})
        rows[0]["payload"]["info"]["total_token_usage"]["output_tokens"] = 0
        log.write_text(json.dumps(rows[0]), encoding="utf-8")
        self.assertIn("4,000 total · 4,000 in (3,000 cached) · 0 out", checks.get_codex_usage(log))


if __name__ == "__main__":
    unittest.main()
