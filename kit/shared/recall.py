import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import budget
from checks import get_codex_parts, get_output_text, get_real_command


def clip(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else f"{flat[: limit - 3]}..."


def get_request_lines(requests: list[str]) -> list[str]:
    numbered = list(enumerate(requests, 1))
    shown = [*numbered[:5], *numbered[-35:]] if len(numbered) > 40 else numbered
    limit = max(120, min(400, 5000 // max(1, len(shown))))
    lines: list[str] = []
    last = 0
    for num, text in shown:
        if num > last + 1:
            lines.append(f"... {num - last - 1} more ...")
        lines.append(f"{num}. {clip(text, limit)}")
        last = num
    return lines


def shorten_paths(paths: list[str]) -> tuple[str, dict[str, str]]:
    home = str(Path.home()).replace("\\", "/").rstrip("/")
    home_low = home.lower()
    norm: dict[str, str] = {}
    for raw in paths:
        if raw in norm:
            continue
        clean = raw.replace("\\", "/")
        if home and clean.lower().startswith(home_low + "/"):
            clean = "~" + clean[len(home):]
        norm[raw] = clean
    pending: dict[str, str] = {
        raw: clean for raw, clean in norm.items() if clean.startswith(("~/", "/")) or re.match(r"^[A-Za-z]:/", clean)
    }
    aliases: list[tuple[str, str]] = []
    short = dict(norm)
    while pending:
        label = f"[{len(aliases) + 1}]"
        counts: Counter[str] = Counter()
        display: dict[str, str] = {}
        for clean in pending.values():
            parts = clean.split("/")[:-1]
            for depth in range(2, len(parts) + 1):
                prefix = "/".join(parts[:depth])
                if len(prefix) < 16:
                    continue
                key = prefix.lower()
                counts[key] += 1
                display.setdefault(key, prefix)
        best_key = ""
        best_gain = 0
        extra = 7 if not aliases else 2
        for key, count in counts.items():
            if count < 2:
                continue
            prefix = display[key]
            gain = count * (len(prefix) - len(label)) - len(label) - 1 - len(prefix) - extra
            if gain > best_gain:
                best_gain = gain
                best_key = key
        if best_gain < 24 or not best_key:
            break
        prefix = display[best_key]
        aliases.append((label, prefix))
        for raw, clean in list(pending.items()):
            if clean.lower().startswith(best_key + "/"):
                short[raw] = label + clean[len(prefix):]
                del pending[raw]
    legend = f"Paths: {', '.join(f'{label}={prefix}' for label, prefix in aliases)}" if aliases else ""
    return legend, short


class Work:
    def __init__(self) -> None:
        self.changed: Counter[str] = Counter()
        self.reads: Counter[str] = Counter()
        self.notes: dict[str, list[str]] = {}
        self.commands: list[str] = []
        self.pending: dict[str, list[tuple[str, str]]] = {}

    def add(self, call: str, action: str, value: str) -> None:
        self.pending.setdefault(call, []).append((action, value))
        if not call:
            self.finish(call)

    def finish(self, call: str, output: str = "", failed: bool = False) -> None:
        actions = self.pending.pop(call, [])
        if len(actions) > 1:
            output = ""
        for action, value in actions:
            if action == "run":
                self.run(value, output, failed)
            elif not failed and action == "read":
                self.read(value, output)
            elif not failed and action == "edit":
                self.edit(value)

    def edit(self, path: str) -> None:
        self.changed[path] += 1
        self.notes.pop(path, None)

    def read(self, path: str, output: str = "") -> None:
        if not path or re.search(r"(^|[\\/])(?:\.env$|\.?secrets[\\/])", path, re.I):
            return
        self.reads[path] += 1
        notes = self.notes.pop(path, [])
        span = re.search(r"^Showing lines (\d+-\d+) of \d+", output, re.M)
        numbers = re.findall(r"^[ \t]*(\d+)→", output, re.M)
        if span:
            notes.append(f"lines {span[1]}")
        elif numbers:
            notes.append(f"lines {numbers[0]}-{numbers[-1]}")
        names = re.findall(
            r"^[ \t]*(?:\d+→[ \t]*)?(?:(?:export|default|async|public|private|static)\s+)*(?:class|def|function|interface|enum|func|fn|struct)\s+([A-Za-z_]\w{0,55})\b",
            output, re.M,
        )
        notes.extend(names[:4])
        self.notes[path] = list(dict.fromkeys(notes))[-6:]

    def run(self, command: str, output: str = "", failed: bool = False) -> None:
        parts = re.split(r"&&|\|\||[;\n]", get_real_command(command).strip())
        for part in parts:
            text = part.strip()
            if not text or re.match(r"^(?:rg|grep|find|tree|ls|dir|Get-ChildItem|Select-String|git ls-files)\b", text, re.I):
                continue
            read = re.match(r"^(?:Get-Content|cat|head|tail|sed|type|nl)\s+([^|>]+)", text, re.I)
            if read:
                if failed:
                    continue
                paths = re.findall(r"""'[^']+'|"[^"]+"|[^\s,]+""", read[1])
                files = [path.strip("'\"") for path in paths if re.search(r"""\.\w+['"]?$""", path) and not path.startswith("-")]
                for path in files:
                    self.read(path, output if len(parts) == len(files) == 1 else "")
                continue
            short = clip(text, 200)
            if short in self.commands:
                self.commands.remove(short)
            self.commands.append(short)

    def get_parts(self) -> list[str]:
        for call in list(self.pending):
            self.finish(call)
        parts = [
            "Resume the next unfinished step from the summary. Skip broad scans and batches of repeat reads. "
            "Use the findings below first. If something changed or a detail is missing, search for that symbol or read only the lines you need."
        ]
        changed = self.changed.most_common(10)
        top = sorted(reversed(self.notes), key=lambda path: self.reads[path], reverse=True)[:10]
        legend, short = shorten_paths([*(path for path, _ in changed), *top])
        if legend:
            parts.append(legend)
        if changed:
            parts.append("Files you changed (edit count):\n" + "\n".join(f"- {short[path]} ({count})" for path, count in changed))
        if top:
            lines: list[str] = []
            for path in top:
                note = clip(", ".join(self.notes[path]), 90)
                name = short[path]
                name = name if len(name) <= 110 else f"...{name[-107:]}"
                lines.append(f"- {name} ({self.reads[path]})" + (f" — {note}" if note else ""))
            parts.append("Files already inspected (read count) and what was found:\n" + "\n".join(lines))
        if self.commands:
            parts.append("Your last commands:\n" + "\n".join(f"- {command}" for command in self.commands[-5:]))
        return parts


def get_reply_part(replies: list[str]) -> str:
    kept = ["\n".join(line for line in reply.splitlines() if line.strip()) for reply in replies if reply.strip()]
    if not kept:
        return ""
    return "Your last replies to the user, oldest first:\n" + "\n---\n".join(budget.trim(reply, 900) for reply in kept[-2:])


def get_codex_output(value: Any) -> tuple[str, bool]:
    if isinstance(value, str) and value.lstrip().startswith("{"):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    if isinstance(value, dict) and "output" in value:
        meta = value.get("metadata")
        code = value.get("exit_code", meta.get("exit_code") if isinstance(meta, dict) else None)
        return get_output_text(value["output"]), code not in (0, None)
    text = get_output_text(value)
    return text, bool(re.search(r"Exit code: (?!0\b)-?\d+|Script failed", text))


def get_codex_memory(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    work = Work()
    replies: list[str] = []
    updates: list[str] = []
    for line in text.splitlines():
        try:
            row: Any = json.loads(line)
        except ValueError:
            continue
        body = row.get("payload") if isinstance(row, dict) else None
        if not isinstance(body, dict):
            continue
        kind = body.get("type")
        call = str(body.get("call_id") or "")
        if row.get("type") == "event_msg" and kind == "patch_apply_end" and body.get("success") and isinstance(body.get("changes"), dict):
            for name in body["changes"]:
                work.edit(str(name))
        elif row.get("type") == "event_msg" and kind == "agent_message":
            target = updates if body.get("phase") == "commentary" else replies
            target.append(str(body.get("message") or ""))
        elif row.get("type") == "response_item" and kind in ("custom_tool_call", "function_call"):
            if body.get("name") == "apply_patch":
                continue
            args = body.get("input") or body.get("arguments") or ""
            if body.get("name") == "read_file":
                try:
                    data = json.loads(args) if isinstance(args, str) else args
                except ValueError:
                    continue
                if isinstance(data, dict):
                    work.add(call, "read", str(data.get("file_path") or data.get("path") or ""))
                continue
            for _, action, value in get_codex_parts(str(args)):
                if action == "run":
                    work.add(call, action, value)
        elif row.get("type") == "response_item" and kind in ("function_call_output", "custom_tool_call_output"):
            work.finish(call, *get_codex_output(body.get("output")))
    parts = [
        "[compact-memory] Codex just compacted this chat. It keeps your requests but drops the work details, "
        "so agent-setup rebuilt them from the chat log. If they disagree with the summary or newer messages, those win.",
        *work.get_parts(),
    ]
    if updates:
        parts.append("Last progress update:\n" + clip(updates[-1], 350))
    reply = get_reply_part(replies)
    if reply:
        parts.append(reply)
    parts.append(f"Full chat log: {path}. Read single lines with rg or a short python snippet, never the whole file.")
    return "\n\n".join(parts)


def get_claude_memory(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    work = Work()
    replies: list[str] = []
    for line in text.splitlines():
        try:
            row: Any = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("type") not in ("assistant", "user") or row.get("isSidechain"):
            continue
        message = row.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if row.get("type") == "user":
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    work.finish(str(block.get("tool_use_id") or ""), get_output_text(block.get("content")), bool(block.get("is_error")))
            continue
        if isinstance(content, str):
            if content.strip():
                replies.append(content)
            continue
        if not isinstance(content, list):
            continue
        texts: list[str] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text" and isinstance(block.get("text"), str) and block["text"].strip():
                texts.append(block["text"])
            elif kind == "tool_use":
                name = str(block.get("name") or "")
                tool_input = block.get("input")
                if not isinstance(tool_input, dict):
                    continue
                call = str(block.get("id") or "")
                if name in ("Edit", "Write", "MultiEdit") and tool_input.get("file_path"):
                    work.add(call, "edit", str(tool_input["file_path"]))
                elif name == "NotebookEdit" and tool_input.get("notebook_path"):
                    work.add(call, "edit", str(tool_input["notebook_path"]))
                elif name == "Read" and tool_input.get("file_path"):
                    work.add(call, "read", str(tool_input["file_path"]))
                elif name == "Bash" and tool_input.get("command"):
                    work.add(call, "run", str(tool_input["command"]))
        if texts:
            replies.append("\n".join(texts))
    parts = [
        "[compact-memory] Claude just compacted this chat and its summary drops older details. "
        "agent-setup rebuilt the work list below from the chat log. If it disagrees with the summary or newer messages, they win.",
        *work.get_parts(),
    ]
    reply = get_reply_part(replies)
    if reply:
        parts.append(reply)
    parts.append(f"Full chat log: {path}. Read single lines with rg or a short python snippet, never the whole file.")
    return "\n\n".join(parts)
