import json
import os
import sqlite3
import sys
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
        return f"{get_short(self.cached)} cached · {get_short(self.new)} in · {get_short(self.out)} out"


def get_short(amount: int) -> str:
    if amount >= 999_500:
        return f"{amount / 1_000_000:.1f}M"
    if amount >= 9_950:
        return f"{amount / 1000:.0f}k"
    if amount >= 1000:
        return f"{amount / 1000:.1f}k"
    return str(amount)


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


def get_agy_chats(folder: Path, chat: str) -> list[str]:
    links = get_rows(folder / "conversation_summaries.db", "SELECT conversation_id, parent_id FROM conversation_parents")
    chats = [chat]
    for parent in chats:
        chats.extend(str(child) for child, owner in links if owner == parent and child not in chats)
    return chats


def read_agy(folder: Path, chat: str) -> Totals:
    totals = Totals()
    for name in get_agy_chats(folder, chat):
        for (blob,) in get_rows(folder / "conversations" / f"{name}.db", "SELECT data FROM gen_metadata"):
            try:
                usage = get_fields(get_part(get_part(blob, 1), 4))
            except (IndexError, TypeError):
                continue
            new, out, cached = (value if isinstance(value, int) else 0 for value in (usage.get(key) for key in (2, 3, 5)))
            totals.new += new
            totals.out += out
            totals.cached += cached
    return totals


def read_codex(path: Path) -> Totals:
    size = path.stat().st_size
    with path.open("rb") as file:
        for back in (262_144, size):
            file.seek(max(0, size - back))
            for line in reversed(file.read().splitlines()):
                if b'"token_count"' not in line:
                    continue
                try:
                    usage: Any = json.loads(line)["payload"]["info"]["total_token_usage"]
                    cached = int(usage.get("cached_input_tokens") or 0)
                    return Totals(cached, max(0, int(usage.get("input_tokens") or 0) - cached), int(usage.get("output_tokens") or 0))
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    return Totals()


def read_claude(path: Path) -> Totals:
    calls: dict[str, Totals] = {}
    for log in [path, *sorted((path.with_suffix("") / "subagents").rglob("*.jsonl"))]:
        if not log.is_file():
            continue
        with log.open("rb") as file:
            for line in file:
                if b'"usage"' not in line or b'"assistant"' not in line:
                    continue
                try:
                    message: Any = json.loads(line)["message"]
                    usage = message["usage"]
                    new = int(usage.get("input_tokens") or 0) + int(usage.get("cache_creation_input_tokens") or 0)
                    calls[str(message["id"])] = Totals(int(usage.get("cache_read_input_tokens") or 0), new, int(usage.get("output_tokens") or 0))
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    return Totals(sum(call.cached for call in calls.values()), sum(call.new for call in calls.values()), sum(call.out for call in calls.values()))


def get_agy_line(payload: dict[str, Any]) -> str:
    chat = str(payload.get("conversation_id") or "")
    model = payload.get("model")
    window = payload.get("context_window")
    parts = [str(model.get("display_name") or "") if isinstance(model, dict) else ""]
    used = window.get("used_percentage") if isinstance(window, dict) else None
    if isinstance(used, (int, float)):
        parts.append(f"{used:.0f}% context")
    if chat and Path(chat).name == chat:
        parts.append(read_agy(Path.home() / ".gemini" / "antigravity-cli", chat).get_line())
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
