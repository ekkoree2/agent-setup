import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any


def get_transcript_tokens(transcript: str) -> int:
    if not transcript:
        return 0
    path = Path(transcript)
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            handle.seek(max(0, size - 32768))
            chunk = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return 0
    for line in reversed(chunk.splitlines()):
        if '"input_tokens"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("type") in ("PLANNER_RESPONSE", "CHECKPOINT"):
            return int(row.get("input_tokens") or 0) + int(row.get("cache_read_tokens") or 0)
    return 0


def get_agy_tokens(conversation_id: str, transcript: str) -> int:
    if not re.fullmatch(r"[0-9a-f-]{1,64}", conversation_id):
        return get_transcript_tokens(transcript)
    home = Path.home() / ".gemini"
    surface = next(
        (part.name for part in Path(transcript).parents if part.name in {"antigravity-cli", "antigravity", "antigravity-ide"}),
        "antigravity-cli",
    )
    db = home / surface / "conversations" / f"{conversation_id}.db"
    plugin = home / "config" / "plugins" / "token-optimizer"
    if not db.is_file() or not plugin.is_dir():
        return get_transcript_tokens(transcript)
    if str(plugin) not in sys.path:
        sys.path.insert(0, str(plugin))
    try:
        from antigravity_proto import decode_generation
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=0.5)
    except Exception:
        return get_transcript_tokens(transcript)
    try:
        row = conn.execute("SELECT data FROM gen_metadata ORDER BY idx DESC LIMIT 1").fetchone()
    except sqlite3.Error:
        return get_transcript_tokens(transcript)
    finally:
        conn.close()
    if not row:
        return get_transcript_tokens(transcript)
    decoded = decode_generation(row[0])
    if not isinstance(decoded, dict):
        return get_transcript_tokens(transcript)
    prompt_tokens = int(decoded.get("input_tokens") or 0) + int(decoded.get("cache_read_tokens") or 0)
    return max(int(decoded.get("estimated_tokens_used") or 0), prompt_tokens)


def get_fill(tokens: int, room: int = 120000) -> float:
    return max(0.0, tokens / room) if room > 0 else 0.0


def get_agy_limit() -> int:
    value = os.environ.get("AGY_CLI_AUTO_COMPACT_OVERRIDE", "").strip().upper()
    if re.fullmatch(r"[1-9]\d*K?", value):
        return int(value.removesuffix("K")) * (1000 if value.endswith("K") else 1)
    return 180000


def get_agy_fill(payload: dict[str, Any]) -> float:
    try:
        tokens = get_agy_tokens(str(payload.get("conversationId") or ""), str(payload.get("transcriptPath") or ""))
    except Exception:
        return 1.0
    return get_fill(tokens, get_agy_limit())


def scale(fill: float, big: int, small: int) -> int:
    if fill <= 0.2:
        return big
    if fill >= 0.8:
        return small
    return round(big - (big - small) * ((fill - 0.2) / 0.6))


def trim(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    side = int(limit * 0.4)
    head = text[:side]
    tail = text[-side:]
    if head.rfind("\n") > side / 2:
        head = head[: head.rfind("\n")]
    if 0 <= tail.find("\n") < side / 2:
        tail = tail[tail.find("\n") + 1 :]
    middle = text[len(head) : len(text) - len(tail)]
    lines = middle.split("\n")
    picked: list[str] = []
    room = limit - len(head) - len(tail)
    for line in lines:
        if not re.search(r"error|fail|exception|traceback|panic|assert|warn|denied|cannot|not found|undefined|expected", line, re.I):
            continue
        short = f"{line[:300]} ..." if len(line) > 300 else line
        if len(short) + 1 > room:
            break
        picked.append(short)
        room -= len(short) + 1
    cut = len(lines) - len(picked)
    marker = f"... [cut {cut} lines, kept {len(picked)} error lines] ..." if picked else f"... [cut {cut} lines] ..."
    return "\n".join(part for part in (head, marker, *picked, "..." if picked else "", tail) if part)
