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

    def test_agy_fill_uses_the_active_compact_limit(self) -> None:
        with patch.object(budget, "get_agy_tokens", return_value=90000):
            for value, fill in (("180K", 0.5), ("", 0.5), ("120K", 0.75), ("150000", 0.6)):
                with patch.dict("os.environ", {"AGY_CLI_AUTO_COMPACT_OVERRIDE": value}):
                    self.assertEqual(budget.get_agy_fill({}), fill)
        self.assertEqual(budget.get_fill(90000), 0.75)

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
        path.write_bytes((b"x" * 39 + b"\n") * 95)
        self.assertEqual(reads.get_read_plan(path, path.stat().st_size, None, None, None, True, 1.0)[1], None)
        path.write_bytes((b"x" * 39 + b"\n") * 200)
        span, edit, reason = reads.get_read_plan(path, path.stat().st_size, None, None, None, True, 1.0)
        self.assertEqual(span, (1, 50, 0))
        self.assertEqual(edit, {"StartLine": 1, "EndLine": 50})
        self.assertIsNone(reason)
        span, edit, reason = reads.get_read_plan(path, path.stat().st_size, 51, None, None, True, 1.0)
        self.assertEqual((span, edit, reason), ((51, 122, 0), {"EndLine": 122}, None))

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
            shell.emit_output("test", "".join(f"word {idx}\n" for idx in range(280)), "", 1500)
            self.assertNotIn("full output", output.getvalue())
            shell.emit_output("test", "".join(f"word {idx}\n" for idx in range(340)), "", 1500)
        self.assertIn("full output: saved.txt", output.getvalue())

    def test_codex_help_is_wrapped_and_sessions_are_left_alone(self) -> None:
        for args in (["--help"], ["--version"], ["exec", "-h"], ["exec", "--help"]):
            self.assertTrue(shell.is_allowed(["codex.exe", *args]))
            self.assertTrue(shell.should_wrap_ps(f"claude --help; codex {' '.join(args)} | Select-Object -First 10"))
        for args in ([], ["exec", "-"], ["exec", "prompt", "--help"], ["resume"], ["--", "--help"]):
            self.assertFalse(shell.is_allowed(["codex", *args]))
            self.assertFalse(shell.should_wrap_ps(f"git status; codex {' '.join(args)}"))

    def test_failed_output_keeps_more_text_and_saves_the_full_error(self) -> None:
        lines = "".join(f"line {idx}\n" for idx in range(830))
        with patch.object(shell, "spill_raw", return_value="saved.txt") as save, redirect_stdout(io.StringIO()) as output:
            shell.emit_output("test", lines, "error: build failed", 1500, 1)
            save.assert_not_called()
            self.assertIn(lines, output.getvalue())
        raw = f"{lines}error: build failed\n{lines}"
        with patch.object(shell, "spill_raw", return_value="saved.txt") as save, redirect_stdout(io.StringIO()) as output:
            shell.emit_output("test", raw, "", 1500, 1)
            save.assert_called_once_with("test", raw)
            self.assertIn("error: build failed", output.getvalue())
            self.assertIn("full output: saved.txt", output.getvalue())

    def test_failed_spill_does_not_drop_output(self) -> None:
        raw = "x" * 3800
        with patch.object(shell, "spill_raw", return_value=""), redirect_stdout(io.StringIO()) as output:
            shell.emit_output("test", raw, "", 1500)
        self.assertEqual(output.getvalue(), raw + "\n")

    def test_null_bytes_are_removed_from_output_and_spill_files(self) -> None:
        raw = "".join(f"alpha\x00beta {idx}\n" for idx in range(500))
        with patch.object(tempfile, "gettempdir", return_value=str(self.folder)), redirect_stdout(io.StringIO()) as output:
            shell.emit_output("test", raw, "", 1500)
            direct = Path(shell.spill_raw("direct", "a\x00b\x00c"))
        self.assertNotIn("\x00", output.getvalue())
        self.assertIn("alpha beta 0", output.getvalue())
        self.assertIn("full output:", output.getvalue())
        paths = [p for p in (self.folder / "agent-setup-cmd-out").glob("*.txt") if p != direct]
        self.assertEqual(len(paths), 1)
        saved = paths[0].read_bytes()
        self.assertNotIn(b"\x00", saved)
        self.assertIn(b"alpha beta 0", saved)
        self.assertEqual(direct.read_text(encoding="utf-8"), "a b c")
        with patch.object(shell, "spill_raw", return_value=""), redirect_stdout(io.StringIO()) as output:
            shell.emit_output("test", "a\x00b" * 1300, "", 1500)
        self.assertNotIn("\x00", output.getvalue())
        self.assertIn("a b", output.getvalue())

    def test_should_wrap_ps_recognizes_py_script_vars(self) -> None:
        self.assertTrue(shell.should_wrap_ps('$p = "C:\\tmp\\run.py"; py -B $p'))
        self.assertTrue(shell.should_wrap_ps('$dst = Join-Path $env:TEMP "run.py"; py -u -B $dst'))
        self.assertFalse(shell.should_wrap_ps("py $unknown"))
        self.assertFalse(shell.should_wrap_ps('$p = "C:\\tmp\\bash_compress_win.py"; py -B $p'))

    def test_read_byte_grace_caps_oversized_reads(self) -> None:
        path = self.folder / "wide.txt"
        path.write_text(("x" * 95 + "\n") * 80, encoding="utf-8")
        size = path.stat().st_size
        bounded_span, bounded_edit, _ = reads.get_read_plan(path, size, 1, 80, None, True, 0.0)
        self.assertIsNotNone(bounded_edit)
        assert bounded_span is not None
        self.assertLess(bounded_span[1], 80)
        open_span, open_edit, _ = reads.get_read_plan(path, size, None, None, None, True, 1.0)
        self.assertIsNotNone(open_edit)
        assert open_span is not None
        self.assertLess(open_span[1], 50)
