import json
import os
import sqlite3
import sys
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class Totals:
    cached: int = 0
    new: int = 0
    out: int = 0

    def get_line(self) -> str:
        amount = self.cached + self.new
        return f"{amount + self.out:,} total · {amount:,} in ({self.cached:,} cached) · {self.out:,} out"


def read_number(data: bytes, spot: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        part = data[spot]
        spot += 1
        value |= (part & 127) << shift
        if part < 128:
            return value, spot
        shift += 7


def get_fields(data: bytes) -> dict[int, int | bytes]:
    fields: dict[int, int | bytes] = {}
    spot = 0
    while spot < len(data):
        head, spot = read_number(data, spot)
        kind = head & 7
        if kind == 0:
            value, spot = read_number(data, spot)
            fields.setdefault(head >> 3, value)
            continue
        if kind == 2:
            size, spot = read_number(data, spot)
        elif kind in (1, 5):
            size = 8 if kind == 1 else 4
        else:
            break
        fields.setdefault(head >> 3, data[spot : spot + size])
        spot += size
    return fields


def get_part(data: bytes, key: int) -> bytes:
    value = get_fields(data).get(key)
    return value if isinstance(value, bytes) else b""


def get_rows(path: Path, query: str) -> list[tuple[Any, ...]]:
    if not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=0.5)) as conn:
            return conn.execute(query).fetchall()
    except sqlite3.Error:
        return []


def get_agy_chats(folder: Path, chat: str, include_parent: bool = False) -> list[str]:
    links = dict(get_rows(folder / "conversation_summaries.db", "SELECT conversation_id, parent_id FROM conversation_parents"))
    if include_parent:
        seen: set[str] = set()
        while links.get(chat) and chat not in seen:
            seen.add(chat)
            chat = links[chat]
    chats = [chat]
    for parent in chats:
        chats.extend(str(child) for child, owner in links.items() if owner == parent and child not in chats)
    return chats


def get_agy_usage(data: bytes) -> dict[str, int]:
    fields = get_fields(data)
    keys = {"input_tokens": 2, "output_tokens": 3, "cache_read_tokens": 5, "thinking_tokens": 9}
    return {name: value if isinstance(value := fields.get(key), int) else 0 for name, key in keys.items()}


def get_agy_checkpoints(db: Path) -> list[dict[str, int]]:
    calls: list[dict[str, int]] = []
    for (blob,) in get_rows(db, "SELECT metadata FROM steps WHERE step_type = 23"):
        try:
            usage = get_agy_usage(get_part(blob, 9))
        except (IndexError, TypeError):
            continue
        if usage["input_tokens"] or usage["output_tokens"] or usage["cache_read_tokens"]:
            calls.append(usage)
    return calls


def get_agy_calls(db: Path, decode: Callable[[bytes], dict[str, Any] | None] | None = None) -> Iterator[dict[str, Any]]:
    for (blob,) in get_rows(db, "SELECT data FROM gen_metadata ORDER BY idx"):
        try:
            call = decode(blob) if decode else None
        except (IndexError, TypeError, ValueError):
            call = None
        if not call:
            try:
                call = get_agy_usage(get_part(get_part(blob, 1), 4))
            except (IndexError, TypeError):
                continue
        if any(call.get(key) for key in ("input_tokens", "output_tokens", "cache_read_tokens")):
            yield call


def read_agy(folder: Path, chat: str) -> Totals:
    totals = Totals()
    for name in get_agy_chats(folder, chat):
        db = folder / "conversations" / f"{name}.db"
        for call in [*get_agy_calls(db), *get_agy_checkpoints(db)]:
            totals.new += call["input_tokens"]
            totals.out += call["output_tokens"]
            totals.cached += call["cache_read_tokens"]
    return totals


def get_codex_totals(usage: dict[str, Any]) -> Totals:
    cached = int(usage.get("cached_input_tokens") or 0)
    amount = int(usage.get("input_tokens") or 0)
    out = int(usage.get("output_tokens") or 0)
    total = int(usage.get("total_tokens") or 0)
    if usage.get("input_tokens") is None and usage.get("output_tokens") is not None:
        amount = max(0, total - out)
    elif usage.get("output_tokens") is None and usage.get("input_tokens") is not None:
        out = max(0, total - amount)
    return Totals(cached, max(0, amount - cached), out)


def read_codex(path: Path) -> Totals:
    size = path.stat().st_size
    with path.open("rb") as file:
        for back in (262_144, size):
            file.seek(max(0, size - back))
            for line in reversed(file.read().splitlines()):
                if b'"token_count"' not in line:
                    continue
                try:
                    body = json.loads(line)["payload"]
                    if body.get("type") != "token_count":
                        continue
                    info = body.get("info") or {}
                    usage = info.get("total_token_usage")
                    if usage:
                        return get_codex_totals(usage)
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
            if back >= size:
                break
    return Totals()


@dataclass
class ClaudeUsage(Totals):
    writes: int = 0
    thinking: int = 0
    calls: int = 0
    model: str = ""
    last_in: int = 0
    last_cached: int = 0
    last_out: int = 0


def get_count(usage: dict[str, Any], key: str) -> int:
    try:
        return max(0, int(usage.get(key) or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def get_claude_usage(path: Path, on_tool: Callable[[dict[str, Any]], None] | None = None) -> ClaudeUsage:
    totals = ClaudeUsage()
    calls: dict[str, dict[str, Any]] = {}
    for log in [path, *sorted((path.with_suffix("") / "subagents").rglob("*.jsonl"))]:
        if not log.is_file():
            continue
        with log.open("rb") as file:
            for index, line in enumerate(file):
                if b'"usage"' not in line and not (on_tool and (b'"tool_use"' in line or b'"tool_result"' in line)):
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                message = row.get("message") if isinstance(row, dict) else None
                if not isinstance(message, dict) or message.get("model") == "<synthetic>":
                    continue
                content = message.get("content")
                if on_tool and isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict):
                            on_tool(part)
                usage = message.get("usage")
                if not isinstance(usage, dict) or not usage:
                    continue
                key = str(message.get("id") or row.get("requestId") or f"{log}:{index}")
                calls[key] = usage
                if log == path and not row.get("isSidechain"):
                    totals.model = message.get("model") or totals.model
                    totals.last_in = get_count(usage, "input_tokens") + get_count(usage, "cache_creation_input_tokens")
                    totals.last_cached = get_count(usage, "cache_read_input_tokens")
                    totals.last_out = get_count(usage, "output_tokens")
    totals.calls = len(calls)
    for usage in calls.values():
        extra = [item for item in usage.get("iterations") or [] if isinstance(item, dict) and item.get("type") == "compaction"]
        for item in [usage, *extra]:
            totals.new += get_count(item, "input_tokens")
            totals.writes += get_count(item, "cache_creation_input_tokens")
            totals.cached += get_count(item, "cache_read_input_tokens")
            totals.out += get_count(item, "output_tokens")
            details = item.get("output_tokens_details")
            if isinstance(details, dict):
                totals.thinking += get_count(details, "thinking_tokens")
    totals.new += totals.writes
    return totals


def read_claude(path: Path) -> Totals:
    usage = get_claude_usage(path)
    return Totals(usage.cached, usage.new, usage.out)


def get_agy_line(payload: dict[str, Any]) -> str:
    chat = str(payload.get("conversation_id") or "")
    model = payload.get("model")
    window = payload.get("context_window")
    parts = [str(model.get("display_name") or "") if isinstance(model, dict) else ""]
    used = window.get("used_percentage") if isinstance(window, dict) else None
    if isinstance(used, (int, float)):
        parts.append(f"{used:.0f}% context")
    if chat and Path(chat).name == chat:
        totals = read_agy(Path.home() / ".gemini" / "antigravity-cli", chat)
        parts.append(totals.get_line() if totals.new or totals.cached or totals.out else "usage unavailable")
    return " · ".join(part for part in parts if part)


def main() -> int:
    if len(sys.argv) > 2 and sys.argv[1] == "claude":
        sys.stdout.write(json.dumps(asdict(read_claude(Path(sys.argv[2])))))
        return 0
    try:
        payload: Any = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        line = get_agy_line(payload) if isinstance(payload, dict) else ""
    except Exception:
        line = ""
    sys.stdout.buffer.write(f"{line}{os.linesep}".encode())
    return 0


if __name__ == "__main__":
    sys.exit(main())
