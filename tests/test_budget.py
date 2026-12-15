import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from kit.shared import budget

with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules, budget=budget):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kit/agy/agent-rules"))
    import bash_compress_win as shell
    import read_dedup as reads


class BudgetTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder: Path = Path(temp.name)

    def test_read_scales_and_explicit_range_gets_more_room(self) -> None:
        path = self.folder / "sample.txt"
        path.write_text("short\n" * 500, encoding="utf-8")
        for fill, lines in [(0.2, 120), (0.5, 100), (0.8, 80)]:
            span, edit, reason = reads.get_read_plan(path, path.stat().st_size, None, None, None, True, fill)
            self.assertEqual(span, (1, lines, 0))
            self.assertEqual(edit, {"StartLine": 1, "EndLine": lines})
            self.assertIsNone(reason)
        span, edit, reason = reads.get_read_plan(path, path.stat().st_size, 101, 300, None, True, 1.0)
        self.assertEqual((span, edit, reason), ((101, 300, 0), None, None))

    def test_read_keeps_short_tail_and_counts_line_numbers(self) -> None:
        path = self.folder / "sample.txt"
        path.write_text("ok\n" * 178, encoding="utf-8")
        self.assertEqual(reads.get_read_plan(path, path.stat().st_size, None, None, None, True, 1.0)[1], None)
        path.write_bytes((b"x" * 39 + b"\n") * 200)
        span, edit, reason = reads.get_read_plan(path, path.stat().st_size, None, None, None, True, 1.0)
        self.assertEqual(span, (1, 72, 0))
        self.assertEqual(edit, {"StartLine": 1, "EndLine": 72})
        self.assertIsNone(reason)

    def test_long_lines_get_unique_full_files_even_under_limit(self) -> None:
        raw = "x" * 850
        with patch.object(tempfile, "gettempdir", return_value=str(self.folder)), redirect_stdout(io.StringIO()) as output:
            for suffix in ["a", "b"]:
                shell.emit_output("test", raw + suffix, "", 1500)
        paths = list((self.folder / "agent-setup-cmd-out").glob("*.txt"))
        self.assertEqual({p.read_text() for p in paths}, {raw + "a", raw + "b"})
        self.assertEqual(output.getvalue().count("full output:"), 2)

    def test_output_a_bit_over_the_limit_stays_whole(self) -> None:
        with patch.object(shell, "spill_raw", return_value="saved.txt"), redirect_stdout(io.StringIO()) as output:
            shell.emit_output("test", "word\n" * 699, "", 1500)
            self.assertNotIn("full output", output.getvalue())
            shell.emit_output("test", "".join(f"word {idx}\n" for idx in range(900)), "", 1500)
        self.assertIn("full output: saved.txt", output.getvalue())

    def test_failed_spill_does_not_drop_output(self) -> None:
        raw = "x" * 3800
        with patch.object(shell, "spill_raw", return_value=""), redirect_stdout(io.StringIO()) as output:
            shell.emit_output("test", raw, "", 1500)
        self.assertEqual(output.getvalue(), raw + "\n")
