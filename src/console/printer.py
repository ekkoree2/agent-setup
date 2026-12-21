import msvcrt
import os
import sys
import time
from collections import Counter
from datetime import datetime

from kit.shared.tokens import Totals
from src.models import Agent, Context, Mode, Result, Status, UsageSnapshot


class Printer:
    def __init__(self) -> None:
        self.counts: Counter[Status] = Counter()
        self.title: str = ""
        self.has_color: bool = sys.stdout.isatty()
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if self.has_color:
            os.system("")

    def _paint(self, text: str, code: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.has_color else text

    def clear_screen(self) -> None:
        if self.has_color:
            sys.stdout.write("\033[2J\033[H")
            sys.stdout.flush()

    def show_header(self, agents: tuple[Agent, ...], mode: Mode, is_forced: bool) -> None:
        names = " · ".join(agent.key for agent in agents)
        mode_text = f"{mode.value} (force)" if is_forced else mode.value
        scopes = {
            Mode.SETUP: ("kit", "token optimizer + fresh-start"),
            Mode.PREVIEW: ("kit", "token optimizer + fresh-start"),
            Mode.APPLY: ("scope", "models, effort & api (fast)"),
            Mode.SWITCH: ("scope", "api switch only"),
            Mode.SAVE: ("scope", "copy live setup into kit/"),
            Mode.USAGE: ("view", "recent sessions & limits"),
        }
        scope_label, scope_text = scopes[mode]
        rows = [
            (f"{self._paint('>_', '36')} {self._paint('agent-setup', '1;97')}", 14),
            ("", 0),
            (f"{self._paint('agents', '90')}  {names}", 8 + len(names)),
            (f"{self._paint('mode', '90')}    {mode_text}", 8 + len(mode_text)),
            (f"{self._paint(f'{scope_label:<8}', '90')}{scope_text}", 8 + len(scope_text)),
        ]
        border = self._paint
        width = 62
        print(border(f"╭{'─' * width}╮", "90"), flush=True)
        for content, length in rows:
            pad = max(0, width - 4 - length)
            print(f"{border('│', '90')}  {content}{' ' * pad}  {border('│', '90')}", flush=True)
        print(border(f"╰{'─' * width}╯", "90"), flush=True)

    def show(self, title: str, result: Result) -> None:
        if title != self.title:
            self.title = title
            print(f"\n{self._paint('•', '36')} {self._paint(title, '1;97')}", flush=True)
        self.counts[result.status] += 1
        rail = self._paint("  │ ", "90")
        glyph = self._paint(result.status.glyph, result.status.color)
        if result.status in (Status.OK, Status.SKIP):
            text = self._paint(result.text, "90")
        elif result.status is Status.FAIL:
            text = self._paint(result.text, "91")
        else:
            text = result.text
        print(f"{rail}{glyph} {text}", flush=True)

    def show_summary(self, context: Context, mode: Mode) -> None:
        print(f"\n{self._paint('─' * 64, '90')}", flush=True)
        parts = [
            self._paint(f"{self.counts[status]} {status.label}", status.color)
            for status in Status
            if self.counts[status]
        ]
        empty = "nothing changed" if mode is Mode.APPLY else "nothing to do"
        print(f"  {self._paint(' · ', '90').join(parts) or self._paint(empty, '90')}")
        if context.is_preview:
            print(f"  {self._paint('preview', '90')}  {self._paint('nothing was changed', '90')}")
        elif context.backup.folder.exists():
            print(f"  {self._paint('backup', '90')}   {context.backup.folder}")
        has_changes = (self.counts[Status.ADD] + self.counts[Status.SET]) > 0
        if mode in (Mode.SETUP, Mode.APPLY, Mode.SWITCH) and has_changes:
            keys = [agent.key for agent in context.agents]
            names = keys[0] if len(keys) == 1 else f"{', '.join(keys[:-1])} and {keys[-1]}"
            print(f"  {self._paint('next', '90')}     restart {names} to use the changes")

    def show_usage(self, snapshots: list[UsageSnapshot]) -> None:
        rail = self._paint("  │ ", "90")
        for snap in snapshots:
            print(f"\n{self._paint('•', '36')} {self._paint(snap.agent.key, '1;97')}", flush=True)
            if snap.note:
                print(f"{rail}{self._paint(snap.note, '90')}", flush=True)
                continue
            ago = self._format_ago(snap.active_at)
            model_line = f"{self._paint(snap.model or snap.agent.key, '97')}"
            if ago:
                model_line = f"{model_line}  {self._paint('·', '90')}  {self._paint(ago, '90')}"
            print(f"{rail}{self._paint('model', '90')}    {model_line}", flush=True)
            if snap.context_max > 0:
                pct = min(100, round(snap.context_used * 100 / snap.context_max))
                bar = self._format_bar(pct)
                used = self._format_tokens(snap.context_used)
                limit = self._format_tokens(snap.context_max)
                print(f"{rail}{self._paint('context', '90')}  {used} / {limit} ({pct}%)  {bar}", flush=True)
            totals = Totals(snap.cached_tokens, snap.input_tokens, snap.output_tokens)
            token_parts = [totals.get_line()]
            if snap.thinking_tokens > 0:
                token_parts[-1] += f" ({snap.thinking_tokens:,} thinking)"
            if snap.calls > 0:
                unit = "call" if snap.calls == 1 else "calls"
                token_parts.append(f"{snap.calls} {unit}")
            sep = self._paint(" · ", "90")
            print(f"{rail}{self._paint('tokens', '90')}   {sep.join(token_parts)}", flush=True)
            if totals.new or totals.cached:
                hit = totals.cached / (totals.new + totals.cached)
                writes = f" ({snap.cache_writes:,} written to cache)" if snap.cache_writes else ""
                print(f"{rail}{self._paint('input', '90')}    {totals.new:,} new{writes}{sep}{hit:.1%} cached", flush=True)
            total = sum(snap.tool_chars.values())
            if total:
                top = sorted(snap.tool_chars.items(), key=lambda pair: pair[1], reverse=True)[:3]
                shares = sep.join(f"{name} {size / total:.0%}" for name, size in top)
                print(f"{rail}{self._paint('tools', '90')}    {self._format_tokens(total)} chars{sep}{shares}", flush=True)
            if snap.limits:
                limit_parts: list[str] = []
                for label, remaining, resets_at in snap.limits:
                    color = "92" if remaining > 40 else ("93" if remaining > 15 else "91")
                    text = f"{label}: {self._paint(f'{round(remaining)}% left', color)}"
                    reset = self._format_reset(resets_at)
                    if reset:
                        text = f"{text} {self._paint(f'({reset})', '90')}"
                    limit_parts.append(text)
                print(f"{rail}{self._paint('limits', '90')}   {sep.join(limit_parts)}", flush=True)
            if snap.credits > 0:
                print(f"{rail}{self._paint('credits', '90')}  {snap.credits:.2f}", flush=True)
        print(f"\n{self._paint('─' * 64, '90')}", flush=True)

    def ask_after(self, mode: Mode, has_kept: bool, is_forced: bool, is_quick: bool = False) -> str:
        options: list[tuple[str, str, str]] = []
        if is_quick:
            options.append(("enter", "close", "quit"))
            if has_kept and not is_forced:
                options.append(("f", "re-run with force", "force"))
            options.append(("m", "menu", "menu"))
        else:
            if mode is Mode.PREVIEW:
                options.append(("a", "apply", "apply"))
                if has_kept and not is_forced:
                    options.append(("f", "apply with force", "force"))
            elif mode is Mode.SETUP and has_kept and not is_forced:
                options.append(("f", "re-run with force", "force"))
            elif mode is Mode.USAGE:
                options.append(("r", "refresh", "refresh"))
            options.append(("enter", "back to menu", "menu"))
            options.append(("q", "quit", "quit"))
        parts = [f"{self._paint(f'[{key}]', '36')} {self._paint(label, '97')}" for key, label, _ in options]
        print(f"\n  {'   '.join(parts)}", flush=True)
        allowed = {key: target for key, _, target in options if len(key) == 1}
        default = "quit" if is_quick else "menu"
        while msvcrt.kbhit():
            msvcrt.getwch()
        while True:
            key = msvcrt.getwch()
            if key in ("\x00", "\xe0"):
                msvcrt.getwch()
                continue
            low = key.lower()
            if low in allowed:
                return allowed[low]
            if key in ("\r", "\n", "\x1b", " "):
                return default
            if is_quick and low == "q":
                return "quit"
            if not is_quick and low == "b":
                return "menu"
            if key == "\x03":
                return "quit"

    def _format_tokens(self, amount: int) -> str:
        if amount >= 1_000_000:
            return f"{amount / 1_000_000:.1f}M"
        if amount >= 10_000:
            return f"{round(amount / 1000)}k"
        if amount >= 1000:
            return f"{amount / 1000:.1f}k"
        return str(amount)

    def _format_ago(self, timestamp: float) -> str:
        if timestamp <= 0:
            return ""
        seconds = max(0, int(time.time() - timestamp))
        if seconds < 60:
            return "just now"
        if seconds < 3600:
            return f"{seconds // 60}m ago"
        if seconds < 86400:
            return f"{seconds // 3600}h ago"
        return f"{seconds // 86400}d ago"

    def _format_reset(self, timestamp: int) -> str:
        if timestamp <= 0:
            return ""
        when = datetime.fromtimestamp(timestamp)
        seconds = timestamp - int(time.time())
        if seconds < 86400:
            return when.strftime("%H:%M")
        return when.strftime("%a %H:%M")

    def _format_bar(self, pct: int) -> str:
        filled = min(20, max(0, round(pct * 20 / 100)))
        color = "92" if pct < 60 else ("93" if pct < 85 else "91")
        return f"{self._paint('█' * filled, color)}{self._paint('░' * (20 - filled), '90')}"

    def has_kept(self) -> bool:
        return self.counts[Status.KEPT] > 0

    def has_failed(self) -> bool:
        return self.counts[Status.FAIL] > 0
