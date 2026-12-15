import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kit" / "shared"))
import checks
import tokens


def get_number(value: int) -> bytes:
    parts = bytearray()
    while value > 127:
        parts.append(value & 127 | 128)
        value >>= 7
    return bytes([*parts, value])


def get_blob(new: int, out: int, cached: int) -> bytes:
    usage = b"".join(get_number(key << 3) + get_number(value) for key, value in ((2, new), (3, out), (5, cached)))
    inner = get_number(4 << 3 | 2) + get_number(len(usage)) + usage
    return get_number(1 << 3 | 2) + get_number(len(inner)) + inner


class TokensTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder: Path = Path(temp.name)

    def save_chat(self, name: str, calls: list[tuple[int, int, int]]) -> None:
        path = self.folder / "conversations" / f"{name}.db"
        path.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("CREATE TABLE gen_metadata (idx INTEGER, data BLOB)")
            conn.executemany("INSERT INTO gen_metadata VALUES (?, ?)", [(idx, get_blob(*call)) for idx, call in enumerate(calls)])

    def test_short_numbers(self) -> None:
        self.assertEqual([tokens.get_short(value) for value in (999, 1500, 9_960, 22_400, 999_600, 6_400_000)], ["999", "1.5k", "10k", "22k", "1.0M", "6.4M"])

    def test_agy_adds_calls_and_helpers(self) -> None:
        self.save_chat("main", [(1000, 20, 5000), (300, 10, 6000)])
        self.save_chat("helper", [(7, 8, 9)])
        self.save_chat("other", [(999, 999, 999)])
        with closing(sqlite3.connect(self.folder / "conversation_summaries.db")) as conn, conn:
            conn.execute("CREATE TABLE conversation_parents (conversation_id TEXT, parent_id TEXT)")
            conn.execute("INSERT INTO conversation_parents VALUES ('helper', 'main')")
        self.assertEqual(tokens.read_agy(self.folder, "main"), tokens.Totals(11_009, 1307, 38))
        self.assertEqual(tokens.read_agy(self.folder, "missing"), tokens.Totals())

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
        line = {"systemMessage": "Tokens this chat: 3.0k cached · 22k in · 40 out"}
        self.assertEqual(checks.check_codex({"transcript_path": str(log)}), line)
        self.assertEqual(checks.check_codex({"transcript_path": str(log), "stop_hook_active": True}), line)
        self.assertEqual(checks.check_codex({"transcript_path": str(log), "agent_id": "x"}), {})


if __name__ == "__main__":
    unittest.main()
