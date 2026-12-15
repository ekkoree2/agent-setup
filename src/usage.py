import json
import sqlite3
import sys
from collections import Counter, deque
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

from src.models import Agent, UsageSnapshot


def get_rows(path: Path, tags: tuple[str, ...]) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8-sig", errors="replace") as file:
        for line in file:
            if not any(tag in line for tag in tags):
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


def get_chars(value: Any) -> int:
    if isinstance(value, str):
        return len(value)
    if isinstance(value, list):
        return sum(get_chars(item.get("text")) for item in value if isinstance(item, dict))
    return 0


class ToolSizes:
    def __init__(self) -> None:
        self.names: dict[str, str] = {}
        self.sizes: dict[str, int] = {}

    def add(self, part: dict[str, Any]) -> None:
        kind = part.get("type")
        if kind in ("tool_use", "function_call", "custom_tool_call"):
            key = part.get("call_id") or part.get("id")
            if isinstance(key, str) and isinstance(part.get("name"), str):
                self.names[key] = part["name"]
        elif kind in ("tool_result", "function_call_output", "custom_tool_call_output"):
            key = part.get("call_id") or part.get("tool_use_id")
            if isinstance(key, str):
                self.sizes[key] = get_chars(part.get("output", part.get("content")))

    def get_totals(self) -> dict[str, int]:
        totals: Counter[str] = Counter()
        for key, size in self.sizes.items():
            if size:
                totals[self.names.get(key, "other")] += size
        return totals


def get_agy_tools(db: Path) -> dict[str, int]:
    path = db.parents[1] / "brain" / db.stem / ".system_generated" / "logs" / "transcript_full.jsonl"
    totals: Counter[str] = Counter()
    calls: deque[str] = deque()
    try:
        for row in get_rows(path, ('"PLANNER_RESPONSE"', '"GENERIC"', '"CHECKPOINT"')):
            kind = row.get("type")
            if kind in ("PLANNER_RESPONSE", "CHECKPOINT"):
                calls.clear()
                for call in row.get("tool_calls") or []:
                    if isinstance(call, dict):
                        calls.append(str(call.get("name") or "other"))
            elif kind == "GENERIC" and calls:
                totals[calls.popleft()] += get_chars(row.get("content"))
    except OSError:
        return {}
    return totals


def read_codex(home: Path) -> UsageSnapshot:
    folder = home / ".codex" / "sessions"
    if not folder.is_dir():
        return UsageSnapshot(Agent.CODEX, note="no sessions yet")
    files = sorted(folder.rglob("*.jsonl"), key=lambda path: path.stat().st_mtime, reverse=True)
    for path in files[:15]:
        model = ""
        calls = 0
        last_tc: dict[str, Any] | None = None
        tools = ToolSizes()
        last_total: dict[str, Any] = {}
        rate: dict[str, Any] = {}
        for row in get_rows(path, ('"turn_context"', '"token_count"', '"response_item"')):
            body = row.get("payload")
            if not isinstance(body, dict):
                continue
            kind = row.get("type")
            if kind == "turn_context" and body.get("model"):
                model = str(body["model"])
            elif kind == "response_item":
                tools.add(body)
            elif kind == "event_msg" and body.get("type") == "token_count":
                if isinstance(body.get("rate_limits"), dict):
                    rate = body["rate_limits"]
                data = body.get("info")
                if not isinstance(data, dict):
                    continue
                current = data.get("total_token_usage") or {}
                if not current and not data.get("last_token_usage"):
                    continue
                if not current or current != last_total:
                    calls += 1
                last_total = current
                last_tc = body
        if not last_tc:
            continue
        info: dict[str, Any] = last_tc["info"]
        total: dict[str, Any] = info.get("total_token_usage") or {}
        last: dict[str, Any] = info.get("last_token_usage") or {}
        last_in = int(last.get("input_tokens") or 0)
        last_cached = int(last.get("cached_input_tokens") or 0)
        tot_in = int(total.get("input_tokens") or 0)
        tot_cached = int(total.get("cached_input_tokens") or 0)
        limits: list[tuple[str, float, int]] = []
        for slot in ("primary", "secondary"):
            entry = rate.get(slot)
            if not isinstance(entry, dict) or entry.get("used_percent") is None:
                continue
            mins = int(entry.get("window_minutes") or 0)
            label = "5h" if mins <= 360 else ("weekly" if mins <= 10080 else f"{round(mins / 1440)}d")
            remaining = max(0.0, 100.0 - float(entry["used_percent"]))
            limits.append((label, remaining, int(entry.get("resets_at") or 0)))
        credits_obj = rate.get("credits")
        credits = (
            float(credits_obj["balance"])
            if isinstance(credits_obj, dict) and credits_obj.get("balance") is not None
            else 0.0
        )
        return UsageSnapshot(
            agent=Agent.CODEX,
            model=model or "codex",
            active_at=path.stat().st_mtime,
            context_used=last_in if last_in >= last_cached else last_in + last_cached,
            context_max=int(info.get("model_context_window") or 0),
            input_tokens=max(0, tot_in - tot_cached),
            cached_tokens=tot_cached,
            output_tokens=int(total.get("output_tokens") or 0),
            thinking_tokens=int(total.get("reasoning_output_tokens") or 0),
            last_in=last_in,
            last_out=int(last.get("output_tokens") or 0),
            calls=calls,
            limits=limits,
            credits=credits,
            tool_chars=tools.get_totals(),
        )
    return UsageSnapshot(Agent.CODEX, note="no recent token data")


def read_agy(home: Path) -> UsageSnapshot:
    gemini = home / ".gemini"
    dbs: list[Path] = []
    for surface in ("antigravity-cli", "antigravity", "antigravity-ide"):
        folder = gemini / surface / "conversations"
        if folder.is_dir():
            dbs.extend(folder.glob("*.db"))
    if not dbs:
        return UsageSnapshot(Agent.AGY, note="no conversations yet")
    dbs.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    plugin = gemini / "config" / "plugins" / "token-optimizer"
    if not (plugin / "antigravity_proto.py").is_file():
        return UsageSnapshot(Agent.AGY, note="token optimizer plugin not installed")
    if str(plugin) not in sys.path:
        sys.path.insert(0, str(plugin))
    from antigravity_proto import decode_generation

    decoded: list[dict[str, Any]] = []
    for db in dbs[:15]:
        with closing(sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=0.5)) as conn:
            for (blob,) in conn.execute("SELECT data FROM gen_metadata ORDER BY idx"):
                item = decode_generation(blob)
                if isinstance(item, dict) and any(item.get(key) for key in ("input_tokens", "cache_read_tokens", "output_tokens")):
                    decoded.append(item)
        if decoded:
            break
    if not decoded:
        return UsageSnapshot(Agent.AGY, note="no generations yet")
    last = decoded[-1]
    prompt_tokens = int(last.get("input_tokens") or 0) + int(last.get("cache_read_tokens") or 0)
    return UsageSnapshot(
        agent=Agent.AGY,
        model=str(last.get("model_display_name") or "agy"),
        active_at=db.stat().st_mtime,
        tool_chars=get_agy_tools(db),
        context_used=max(int(last.get("estimated_tokens_used") or 0), prompt_tokens),
        context_max=int(last.get("max_context_tokens") or 1_000_000),
        input_tokens=sum(int(item.get("input_tokens") or 0) for item in decoded),
        cached_tokens=sum(int(item.get("cache_read_tokens") or 0) for item in decoded),
        output_tokens=sum(int(item.get("output_tokens") or 0) for item in decoded),
        thinking_tokens=sum(int(item.get("thinking_tokens") or 0) for item in decoded),
        last_in=int(last.get("input_tokens") or 0),
        last_out=int(last.get("output_tokens") or 0),
        calls=len(decoded),
        credits=sum(float(item.get("credit_cost") or 0.0) for item in decoded),
    )


def read_claude(home: Path) -> UsageSnapshot:
    folder = home / ".claude" / "projects"
    if not folder.is_dir():
        return UsageSnapshot(Agent.CLAUDE, note="no sessions yet")
    files = sorted(
        (path for path in folder.rglob("*.jsonl") if "subagents" not in path.parts),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for path in files[:15]:
        seen: dict[str, tuple[str, dict[str, Any]]] = {}
        fallback = 0
        tools = ToolSizes()
        for row in get_rows(path, ('"usage"', '"tool_use"', '"tool_result"')):
            if row.get("isSidechain"):
                continue
            msg = row.get("message")
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict):
                        tools.add(part)
            usage = msg.get("usage")
            if not isinstance(usage, dict):
                continue
            row_model = str(msg.get("model") or "")
            if row_model == "<synthetic>":
                continue
            msg_id = str(msg.get("id") or "")
            if not msg_id:
                fallback += 1
                msg_id = f"row-{fallback}"
            seen[msg_id] = (row_model, usage)
        if not seen:
            continue
        model = ""
        calls = 0
        tot_in = 0
        writes = 0
        tot_cached = 0
        tot_out = 0
        tot_think = 0
        last_usage: dict[str, Any] | None = None
        for row_model, usage in seen.values():
            calls += 1
            if row_model:
                model = row_model
            tot_in += int(usage.get("input_tokens") or 0)
            writes += int(usage.get("cache_creation_input_tokens") or 0)
            tot_cached += int(usage.get("cache_read_input_tokens") or 0)
            tot_out += int(usage.get("output_tokens") or 0)
            details = usage.get("output_tokens_details")
            if isinstance(details, dict):
                tot_think += int(details.get("thinking_tokens") or 0)
            for item in usage.get("iterations") or []:
                if not isinstance(item, dict) or item.get("type") == "message":
                    continue
                tot_in += int(item.get("input_tokens") or 0)
                writes += int(item.get("cache_creation_input_tokens") or 0)
                tot_cached += int(item.get("cache_read_input_tokens") or 0)
                tot_out += int(item.get("output_tokens") or 0)
            last_usage = usage
        if not last_usage:
            continue
        last_in = int(last_usage.get("input_tokens") or 0) + int(last_usage.get("cache_creation_input_tokens") or 0)
        last_cached = int(last_usage.get("cache_read_input_tokens") or 0)
        context_used = last_in + last_cached
        return UsageSnapshot(
            agent=Agent.CLAUDE,
            model=model or "claude",
            active_at=path.stat().st_mtime,
            context_used=context_used,
            context_max=200_000 if context_used <= 200_000 else 1_000_000,
            input_tokens=tot_in + writes,
            cache_writes=writes,
            cached_tokens=tot_cached,
            output_tokens=tot_out,
            thinking_tokens=tot_think,
            last_in=last_in,
            last_out=int(last_usage.get("output_tokens") or 0),
            calls=calls,
            tool_chars=tools.get_totals(),
        )
    return UsageSnapshot(Agent.CLAUDE, note="no recent token data")


def get_snapshot(home: Path, agent: Agent) -> UsageSnapshot:
    try:
        if agent is Agent.CODEX:
            return read_codex(home)
        if agent is Agent.AGY:
            return read_agy(home)
        return read_claude(home)
    except (OSError, sqlite3.Error, ValueError) as error:
        return UsageSnapshot(agent, note=f"read error: {error}")
