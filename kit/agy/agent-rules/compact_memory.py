import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path.home() / ".agent-setup" / "hooks"))
try:
    import recall
except ImportError:
    recall = None


def get_state_path(conversation_id: str) -> Path:
    return Path(tempfile.gettempdir()) / "agent-setup-compact-memory" / f"{conversation_id}.json"


def load_state(path: Path) -> int:
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return -1
    return int(data.get("step") or 0) if isinstance(data, dict) else -1


def save_state(path: Path, step: int) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"step": step}), encoding="utf-8")
    except OSError:
        pass


def load_rows(text: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        try:
            row: Any = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def get_last_checkpoint(text: str) -> int:
    for line in reversed(text.splitlines()):
        if '"CHECKPOINT"' not in line:
            continue
        try:
            row: Any = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("type") == "CHECKPOINT":
            return int(row.get("step_index") or 0)
    return -1


def get_requests(rows: list[dict[str, Any]]) -> list[str]:
    found: list[str] = []
    for row in rows:
        if row.get("type") != "USER_INPUT" or row.get("source") != "USER_EXPLICIT":
            continue
        body = str(row.get("content") or "").split("<ADDITIONAL_METADATA>")[0]
        text = " ".join(re.sub(r"</?USER_REQUEST>", " ", body).split())
        if not text or text.startswith("[agent-setup judge]"):
            continue
        if found and text.startswith(found[-1]):
            found[-1] = text
        elif not found or not found[-1].startswith(text):
            found.append(text)
    return found


def get_tool_parts(rows: list[dict[str, Any]]) -> list[str]:
    changed: Counter[str] = Counter()
    read: Counter[str] = Counter()
    commands: list[str] = []
    for row in rows:
        calls = row.get("tool_calls")
        for call in calls if isinstance(calls, list) else []:
            args = call.get("args") if isinstance(call, dict) else None
            if not isinstance(args, dict):
                continue
            name = call.get("name")
            path = str(args.get("Path") or "")
            if name in ("edit_file", "write_file") and path:
                changed[path] += 1
            elif name == "read_file" and path:
                read[path] += 1
            elif name == "run_command" and args.get("CommandLine"):
                recall.add_command(commands, str(args.get("CommandLine")))
    return recall.get_work_parts(changed, read, commands)


def get_reply_part(rows: list[dict[str, Any]]) -> str:
    return recall.get_reply_part(
        [str(row.get("content") or "") for row in rows if row.get("type") == "PLANNER_RESPONSE" and row.get("status") == "DONE"]
    )


def get_memory(rows: list[dict[str, Any]], log: Path) -> str:
    parts = [
        "[compact-memory] agy just compacted this chat and its summary drops older details. "
        "agent-setup rebuilt the list below from the chat log. If it disagrees with the summary or newer messages, they win."
    ]
    requests = get_requests(rows)
    if requests:
        parts.append("Every user request in this chat, oldest first:\n" + "\n".join(recall.get_request_lines(requests)))
    parts.extend(get_tool_parts(rows))
    reply = get_reply_part(rows)
    if reply:
        parts.append(reply)
    older = [str(row.get("step_index")) for row in rows if row.get("type") == "CHECKPOINT"][:-1]
    where = f"Full chat log: {log}. Read single rows by step_index with Select-String or a short python snippet, never the whole file."
    parts.append(f"{where} Older summaries are the CHECKPOINT rows at step_index {', '.join(older)}." if older else where)
    return "\n\n".join(parts)


def get_reply(payload: dict[str, Any]) -> dict[str, Any]:
    raw_id = str(payload.get("conversationId") or "")
    root_id = str(payload.get("rootConversationId") or "")
    if recall is None or (root_id and raw_id and root_id != raw_id):
        return {}
    conversation_id = re.sub(r"[^a-zA-Z0-9_-]", "_", raw_id)[:64]
    transcript = str(payload.get("transcriptPath") or "")
    if not conversation_id or not transcript or str(payload.get("lastUserInput") or "").startswith("[agent-setup judge]"):
        return {}
    full = Path(transcript).with_name("transcript_full.jsonl")
    log = full if full.is_file() else Path(transcript)
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    if '"CHECKPOINT"' not in text:
        return {}
    checkpoint = get_last_checkpoint(text)
    state_path = get_state_path(conversation_id)
    if checkpoint < 0 or checkpoint <= load_state(state_path):
        return {}
    save_state(state_path, checkpoint)
    rows = load_rows(text)
    last = max((int(row.get("step_index") or 0) for row in rows), default=0)
    if last - checkpoint > 40:
        return {}
    return {"injectSteps": [{"systemMessage": {"systemMessage": get_memory(rows, log)}}]}


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        payload: Any = json.loads(sys.stdin.buffer.read().decode("utf-8-sig") or "{}")
        reply = get_reply(payload) if isinstance(payload, dict) else {}
    except Exception:
        reply = {}
    sys.stdout.write(json.dumps(reply))
    return 0


if __name__ == "__main__":
    sys.exit(main())
