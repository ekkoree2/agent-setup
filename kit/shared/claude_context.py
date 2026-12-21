from collections import deque
import json
import os
import re
import sys
import tempfile
from context_data import MEMORY, get_style
from pathlib import Path
from typing import Any

try:
    import recall
except ImportError:
    recall = None


def get_claude() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def load_file(path: Path, limit: int = 150) -> str:
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, ValueError):
        return ""
    if not any(line.strip() for line in lines):
        return ""
    if len(lines) > limit:
        lines = [*lines[:limit], f"[cut at {limit}/{len(lines)} lines, read the file if you need the rest]"]
    return f"Source: {path}\n" + "\n".join(lines)


def get_codex_loaded(folder: Path) -> list[Path]:
    chain = [folder, *folder.parents]
    top = next((idx for idx, root in enumerate(chain) if (root / ".git").exists()), 0)
    return [
        root / "CLAUDE.md"
        for root in chain[: top + 1]
        if not any((root / name).is_file() for name in ("AGENTS.md", "AGENTS.override.md"))
    ]


def get_rules(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    parts: list[str] = []
    for path in sorted(folder.rglob("*.md")):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, ValueError):
            continue
        head = text.split("---", 2)[1] if text.startswith("---") and text.count("---") >= 2 else ""
        if re.search(r"^paths:", head, re.M):
            parts.append(f"Scoped rule, read it when its paths match files you work on: {path}\n{head.strip()}")
        else:
            parts.append(load_file(path))
    return parts


def get_skills(skip_dir: Path | None = None) -> str:
    folder = get_claude() / "skills"
    native = {path.parent.name.lower() for path in skip_dir.rglob("SKILL.md")} if skip_dir and skip_dir.is_dir() else set()
    lines: list[str] = []
    for path in sorted(folder.rglob("SKILL.md")) if folder.is_dir() else []:
        if path.parent.name.lower() in native:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")[:2000]
        except (OSError, ValueError):
            continue
        head = text.split("---", 2)[1] if text.startswith("---") and text.count("---") >= 2 else ""
        if skip_dir is not None and re.search(r"^disable-model-invocation:\s*true\b", head, re.M | re.I):
            continue
        about = re.search(r"^description:\s*[\"']?(.+?)[\"']?\s*$", text, re.M)
        lines.append(f"- {path}" + (f": {about.group(1)[:100]}" if about else ""))
    if not lines:
        return ""
    return "Claude skills (read SKILL.md only if needed):\n" + "\n".join(lines)


def is_agent_setup(folder: Path) -> bool:
    for root in (folder, *folder.parents):
        if (root / "kit" / "claude" / "mods").is_dir() and (root / "main.py").is_file():
            return True
        if root.name.lower() == "agent-setup" and (root / "kit").is_dir():
            return True
    return False


def get_langs(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    skip = {
        ".git",
        "node_modules",
        "target",
        "build",
        "dist",
        ".venv",
        "venv",
        "__pycache__",
        ".idea",
        "libs",
        "assets",
        ".ncp",
        ".gradle",
        "out",
        "bin",
        "vendor",
    }
    found: set[str] = set()
    queue: deque[tuple[Path, int]] = deque([(folder, 0)])
    seen = 0
    while queue and seen < 500 and len(found) < 4:
        current, depth = queue.popleft()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            seen += 1
            if seen > 500:
                break
            name = entry.name.lower()
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if depth < 4 and name not in skip and not name.startswith("."):
                    queue.append((Path(entry.path), depth + 1))
                continue
            if name in {"pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "pipfile"} or name.endswith((".py", ".pyi")):
                found.add("python")
            elif name in {"package.json", "tsconfig.json", "jsconfig.json"} or name.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")):
                found.add("js")
            elif name in {"go.mod", "go.sum"} or name.endswith(".go"):
                found.add("go")
            elif name in {"pom.xml", "build.gradle", "build.gradle.kts", ".classpath"} or name.endswith(".java"):
                found.add("java")
    return [lang for lang in ("python", "js", "go", "java") if lang in found]


def get_base(folder: Path | None = None) -> str:
    style = get_style(get_langs(folder) if folder is not None else None)
    has_memory = bool(MEMORY) and (folder is None or is_agent_setup(folder))
    parts = [part for part in (style, MEMORY if has_memory else "") if part]
    if not parts:
        return ""
    what = "code style and agent-setup notes" if has_memory else "code style"
    head = f"[claude-context] User {what}. Current request and project rules win. Don't load other projects or full chat logs."
    return "\n\n".join([head, *parts])


def get_context(folder: Path, loaded: list[Path], skip_skills_dir: Path | None = None) -> str:
    parts: list[str] = [get_base(folder)]
    parts.extend(get_rules(get_claude() / "rules"))
    for root in reversed([folder, *folder.parents]):
        for path in (root / "CLAUDE.md", root / ".claude" / "CLAUDE.md", root / "CLAUDE.local.md"):
            if path not in loaded:
                parts.append(load_file(path))
        parts.extend(get_rules(root / ".claude" / "rules"))
    parts.append(get_skills(skip_skills_dir))
    return "\n\n".join([part for part in parts if part])


def is_temp(folder: Path) -> bool:
    try:
        return folder.is_relative_to(Path(tempfile.gettempdir()).resolve())
    except (OSError, ValueError):
        return False


def has_codex_context(transcript: str) -> bool:
    try:
        with Path(transcript).open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            end = handle.tell()
            chunk = 262144
            overlap = b""
            seen_context = -1
            seen_compact = -1
            while end > 0 and (seen_context < 0 or seen_compact < 0):
                start = max(0, end - chunk)
                handle.seek(start)
                data = handle.read(end - start) + overlap
                text = data.decode("utf-8", errors="replace")
                if seen_context < 0:
                    pos = text.rfind("[claude-context]")
                    if pos >= 0:
                        seen_context = start + pos
                if seen_compact < 0:
                    pos = text.rfind('"type":"compacted"')
                    if pos >= 0:
                        seen_compact = start + pos
                if seen_context >= 0 and seen_compact < 0:
                    return True
                if seen_compact >= 0 and seen_context < 0:
                    return False
                overlap = data[:64]
                end = start
    except OSError:
        return False
    return seen_context > seen_compact


def get_claude_reply(payload: dict[str, Any]) -> dict[str, Any]:
    folder = Path(str(payload.get("cwd") or os.getcwd())).resolve()
    if is_temp(folder):
        return {}
    transcript = str(payload.get("transcript_path") or "")
    memory = recall.get_claude_memory(Path(transcript)) if payload.get("source") == "compact" and transcript and recall else ""
    text = "\n\n".join(part for part in (get_base(folder), memory) if part)
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}} if text else {}


def get_codex_reply(payload: dict[str, Any]) -> dict[str, Any]:
    folder = Path(str(payload.get("cwd") or os.getcwd())).resolve()
    if is_temp(folder):
        return {}
    transcript = str(payload.get("transcript_path") or "")
    is_compact = payload.get("source") == "compact"
    if not is_compact and has_codex_context(transcript):
        return {}
    memory = recall.get_codex_memory(Path(transcript)) if is_compact and transcript and recall else ""
    base = get_context(folder, get_codex_loaded(folder), Path.home() / ".codex" / "skills")
    tip = "Slice big files with Get-Content -TotalCount or Select-Object -Skip/-First." if base else ""
    text = "\n\n".join(part for part in (base, tip, memory) if part)
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}} if text else {}


def should_agy_inject(conversation_id: str, transcript: str) -> bool:
    state_path = Path(tempfile.gettempdir()) / "agent-setup-context" / f"{conversation_id}.json"
    try:
        state: Any = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = None
    try:
        size = Path(transcript).stat().st_size if transcript else 0
    except OSError:
        size = 0
    seen = int(state.get("offset") or 0) if isinstance(state, dict) else -1
    is_due = seen < 0 or seen > size
    if not is_due and size > seen:
        try:
            with Path(transcript).open("rb") as file:
                file.seek(seen)
                is_due = b'"CHECKPOINT"' in file.read(size - seen)
        except OSError:
            is_due = False
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({"offset": size}), encoding="utf-8")
    except OSError:
        pass
    return is_due


def get_agy_reply(payload: dict[str, Any]) -> dict[str, Any]:
    raw_id = str(payload.get("conversationId") or "")
    root_id = str(payload.get("rootConversationId") or "")
    if root_id and raw_id and root_id != raw_id:
        return {}
    conversation_id = re.sub(r"[^a-zA-Z0-9_-]", "_", raw_id)[:64]
    if not conversation_id or str(payload.get("lastUserInput") or "").startswith("[agent-setup judge]"):
        return {}
    spaces = payload.get("workspacePaths")
    folder = (Path(str(spaces[0])) if isinstance(spaces, list) and spaces else Path(os.getcwd())).resolve()
    if is_temp(folder) or not should_agy_inject(conversation_id, str(payload.get("transcriptPath") or "")):
        return {}
    text = get_context(folder, [], Path.home() / ".gemini" / "config" / "skills")
    if text:
        text += "\nSearch symbols first, read only missing ranges, batch lookups, stop once ready."
    return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]} if text else {}


def main() -> int:
    app = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        payload: Any = json.loads(sys.stdin.buffer.read().decode("utf-8-sig") or "{}")
        if not isinstance(payload, dict):
            reply = {}
        elif app == "claude":
            reply = get_claude_reply(payload)
        elif app == "codex":
            reply = get_codex_reply(payload)
        elif app == "agy":
            reply = get_agy_reply(payload)
        else:
            reply = {}
    except Exception:
        reply = {}
    sys.stdout.write(json.dumps(reply))
    return 0


if __name__ == "__main__":
    sys.exit(main())
