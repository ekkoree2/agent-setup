import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

import main as app
from src.console.printer import Printer
from src.models import Agent, Mode, Pick, Status


class QuickSetupTest(unittest.TestCase):
    def _run_main(self, argv: list[str], is_tty: bool = True) -> int:
        fake_in = MagicMock()
        fake_in.isatty.return_value = is_tty
        fake_out = MagicMock()
        fake_out.isatty.return_value = is_tty
        with patch.object(sys, "argv", ["main.py", *argv]), patch.object(sys, "stdin", fake_in), patch.object(sys, "stdout", fake_out):
            return app.main()

    def test_no_args_tty_runs_quick_setup(self) -> None:
        with patch.object(app, "run_quick", return_value=0) as quick, patch.object(app, "run_menu") as menu:
            code = self._run_main([], is_tty=True)
        self.assertEqual(code, 0)
        quick.assert_called_once()
        menu.assert_not_called()

    def test_menu_mode_tty_opens_menu(self) -> None:
        with patch.object(app, "run_menu", return_value=0) as menu, patch.object(app, "run_quick") as quick:
            code = self._run_main(["menu"], is_tty=True)
        self.assertEqual(code, 0)
        menu.assert_called_once()
        quick.assert_not_called()

    def test_menu_mode_rejects_extra_flags(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            self._run_main(["menu", "--force"], is_tty=True)
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("menu takes no other flags", err.getvalue())

    def test_menu_mode_requires_tty(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            self._run_main(["menu"], is_tty=False)
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("interactive terminal", err.getvalue())

    def test_no_args_non_tty_runs_once_without_prompt(self) -> None:
        printer = Printer()
        printer.counts[Status.FAIL] = 1
        with patch.object(app, "run_once", return_value=printer) as run_once, patch.object(app, "run_quick") as quick:
            code = self._run_main([], is_tty=False)
        self.assertEqual(code, 1)
        quick.assert_not_called()
        run_once.assert_called_once()
        args = run_once.call_args.args
        self.assertEqual(args[2], tuple(Agent))
        self.assertEqual(args[3], Mode.SETUP)

    def test_run_quick_closes_on_enter(self) -> None:
        printer = Printer()
        with (
            patch.object(app, "run_once", return_value=printer) as run_once,
            patch.object(printer, "ask_after", return_value="quit") as ask,
            patch.object(app, "run_menu") as menu,
        ):
            code = app.run_quick(Path("home"), Path("kit"))
        self.assertEqual(code, 0)
        run_once.assert_called_once_with(Path("home"), Path("kit"), tuple(Agent), Mode.SETUP, False, Pick(), {}, True)
        ask.assert_called_once_with(Mode.SETUP, False, False, True)
        menu.assert_not_called()

    def test_run_quick_opens_menu_when_requested(self) -> None:
        printer = Printer()
        with (
            patch.object(app, "run_once", return_value=printer),
            patch.object(printer, "ask_after", return_value="menu"),
            patch.object(app, "run_menu", return_value=0) as menu,
        ):
            code = app.run_quick(Path("home"), Path("kit"))
        self.assertEqual(code, 0)
        menu.assert_called_once_with(Path("home"), Path("kit"))

    def test_run_quick_reruns_with_force(self) -> None:
        first = Printer()
        first.counts[Status.KEPT] = 1
        second = Printer()
        with (
            patch.object(app, "run_once", side_effect=[first, second]) as run_once,
            patch.object(first, "ask_after", return_value="force") as first_ask,
            patch.object(second, "ask_after", return_value="quit") as second_ask,
        ):
            code = app.run_quick(Path("home"), Path("kit"))
        self.assertEqual(code, 0)
        self.assertEqual(run_once.call_count, 2)
        self.assertFalse(run_once.call_args_list[0].args[4])
        self.assertTrue(run_once.call_args_list[1].args[4])
        first_ask.assert_called_once_with(Mode.SETUP, True, False, True)
        second_ask.assert_called_once_with(Mode.SETUP, False, True, True)


class AskAfterTest(unittest.TestCase):
    def _ask(self, keys: list[str], mode: Mode, has_kept: bool, is_forced: bool, is_quick: bool, buffered: int = 0) -> tuple[str, str]:
        printer = Printer()
        printer.has_color = False
        kbhits = [True] * buffered + [False]
        out = io.StringIO()
        with (
            redirect_stdout(out),
            patch("src.console.printer.msvcrt.kbhit", side_effect=kbhits),
            patch("src.console.printer.msvcrt.getwch", side_effect=keys),
        ):
            choice = printer.ask_after(mode, has_kept, is_forced, is_quick)
        return choice, out.getvalue()

    def test_quick_prompt_closes_on_enter_and_drains_buffered_keys(self) -> None:
        choice, text = self._ask(["m", "\r"], Mode.SETUP, False, False, True, buffered=1)
        self.assertEqual(choice, "quit")
        self.assertIn("[enter] close", text)
        self.assertIn("[m] menu", text)
        self.assertNotIn("[f]", text)

    def test_quick_prompt_opens_menu_on_m(self) -> None:
        choice, _ = self._ask(["x", "M"], Mode.SETUP, False, False, True)
        self.assertEqual(choice, "menu")

    def test_quick_prompt_offers_force_only_when_kept(self) -> None:
        choice, text = self._ask(["f"], Mode.SETUP, True, False, True)
        self.assertEqual(choice, "force")
        self.assertIn("[f] re-run with force", text)

        ignored_choice, _ = self._ask(["f", "\r"], Mode.SETUP, False, False, True)
        self.assertEqual(ignored_choice, "quit")

    def test_menu_prompt_keeps_existing_defaults(self) -> None:
        choice, text = self._ask(["\r"], Mode.SETUP, False, False, False)
        self.assertEqual(choice, "menu")
        self.assertIn("[enter] back to menu", text)
        self.assertIn("[q] quit", text)
