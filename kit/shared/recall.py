import json
from collections import Counter
from pathlib import Path
from typing import Any

import budget
from checks import get_codex_parts


def clip(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else f"{flat[: limit - 3]}..."


def add_command(commands: list[str], command: str) -> None:
    text = clip(command, 200)
    if text in commands:
        commands.remove(text)
    commands.append(text)


def get_request_lines(requests: list[str]) -> list[str]:
    numbered = list(enumerate(requests, 1))
    shown = [*numbered[:5], *numbered[-35:]] if len(numbered) > 40 else numbered
    limit = max(160, min(500, 7000 // max(1, len(shown))))
    lines: list[str] = []
    last = 0
    for num, text in shown:
        if num > last + 1:
            lines.append(f"... {num - last - 1} more ...")
        lines.append(f"{num}. {clip(text, limit)}")
        last = num
    return lines


def get_work_parts(changed: Counter[str], read: Counter[str], commands: list[str]) -> list[str]:
    parts: list[str] = []
    if changed:
        parts.append("Files you changed (edit count):\n" + "\n".join(f"- {path} ({count})" for path, count in changed.most_common(15)))
    top = [(path, count) for path, count in read.most_common() if path not in changed][:10]
    if top:
        parts.append("Files you read most (read count):\n" + "\n".join(f"- {path} ({count})" for path, count in top))
    if commands:
        parts.append("Your last commands:\n" + "\n".join(f"- {command}" for command in commands[-8:]))
    return parts


def get_reply_part(replies: list[str]) -> str:
    kept = ["\n".join(line for line in reply.splitlines() if line.strip()) for reply in replies if reply.strip()]
    if not kept:
        return ""
    return "Your last replies to the user, oldest first:\n" + "\n---\n".join(budget.trim(reply, 1500) for reply in kept[-2:])


def get_codex_memory(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if '"type":"compacted"' not in text:
        return ""
    changed: Counter[str] = Counter()
    commands: list[str] = []
    replies: list[str] = []
    for line in text.splitlines():
        try:
            row: Any = json.loads(line)
        except ValueError:
            continue
        body = row.get("payload") if isinstance(row, dict) else None
        if not isinstance(body, dict):
            continue
        kind = body.get("type")
        if row.get("type") == "event_msg" and kind == "patch_apply_end" and body.get("success") and isinstance(body.get("changes"), dict):
            for name in body["changes"]:
                changed[str(name)] += 1
        elif row.get("type") == "event_msg" and kind == "agent_message" and body.get("phase") != "commentary":
            replies.append(str(body.get("message") or ""))
        elif row.get("type") == "response_item" and kind in ("custom_tool_call", "function_call"):
            for _, action, value in get_codex_parts(str(body.get("input") or body.get("arguments") or "")):
                if action == "run":
                    add_command(commands, value)
    parts = [
        "[compact-memory] Codex just compacted this chat. It keeps your requests but drops the work details, "
        "so agent-setup rebuilt them from the chat log. If they disagree with the summary or newer messages, those win.",
        *get_work_parts(changed, Counter(), commands),
    ]
    reply = get_reply_part(replies)
    if reply:
        parts.append(reply)
    parts.append(f"Full chat log: {path}. Read single lines with rg or a short python snippet, never the whole file.")
    return "\n\n".join(parts) if len(parts) > 2 else ""
