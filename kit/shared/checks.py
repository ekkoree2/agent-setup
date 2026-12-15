import base64
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class Turn:
    edited: list[str]
    check: str
    is_passed: bool


def is_code(path: str) -> bool:
    return bool(re.search(r"\.(py|pyi|ts|tsx|js|jsx|mjs|cjs|go|rs|java|kt|kts|scala|cs|fs|c|cc|cpp|h|hpp|swift|rb|php|lua|dart|zig|vue|svelte)$", path, re.I))


def get_real_command(command: str) -> str:
    if "bash_compress_win.py" not in command:
        return command
    parts = re.findall(r"'((?:[^']|'')*)'", command)
    parts = [part.replace("''", "'") for part in parts]
    for idx, part in enumerate(parts):
        if part == "ps" and idx + 2 < len(parts):
            try:
                return base64.b64decode(parts[idx + 2]).decode("utf-8")
            except ValueError:
                return command
        if part == "run" and idx + 2 < len(parts):
            return " ".join(parts[idx + 2 :])
    return command


def is_check(command: str) -> bool:
    for part in re.split(r"&&|\|\||;|\||\n", get_real_command(command)):
        words = part.strip().lstrip("&").split()
        while words and re.fullmatch(r"\w+=\S*|sudo|time|env", words[0]):
            words.pop(0)
        if not words:
            continue
        head = re.sub(r"\.(exe|cmd|bat)$", "", re.split(r"[\\/]", words[0].strip("'\""))[-1], flags=re.I).lower()
        rest = " ".join(words[1:]).lower()
        if re.fullmatch(r"pytest|tsc|mypy|pyright|ruff|eslint|jest|vitest|mocha|javac|gofmt|tox|nox", head):
            return True
        if re.fullmatch(r"npx|bunx|pnpx|uvx", head) and re.search(r"\b(pytest|tsc|mypy|pyright|ruff|eslint|jest|vitest|mocha)\b", rest):
            return True
        if re.fullmatch(r"npm|pnpm|yarn|bun|npx|cargo|go|mvn|mvnw|gradle|gradlew|dotnet|make|uv|deno|swift", head):
            if re.search(r"\b(test|tests|check|build|compile|lint|vet|clippy|typecheck|tsc|verify|classes|package)\b", rest):
                return True
        if re.fullmatch(r"python|python3|py", head) and re.search(r"-m\s+(pytest|unittest|py_compile|compileall|mypy|ruff)|\btest\w*\.py\b|-c\s", rest):
            return True
        if head == "node" and re.search(r"--check|--test|\btest\w*\.[cm]?js\b", rest):
            return True
        if head == "claude" and re.search(r"\bplugin\s+(test|validate)\b", rest):
            return True
    return False


def get_script(folder: Path) -> str:
    try:
        data: Any = json.loads((folder / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, dict):
        return ""
    tool = "pnpm" if (folder / "pnpm-lock.yaml").is_file() else "yarn" if (folder / "yarn.lock").is_file() else "bun" if (folder / "bun.lockb").is_file() else "npm"
    test = str(scripts.get("test") or "")
    if test and "no test specified" not in test:
        return f"{tool} test"
    name = next((key for key in ("typecheck", "check", "build", "lint") if scripts.get(key)), "")
    return f"{tool} run {name}" if name else ""


def find_check(files: list[str]) -> tuple[str, str]:
    is_windows = os.name == "nt"
    folder = Path(files[-1]).parent
    for _ in range(8):
        try:
            names = [entry.name for entry in folder.iterdir()]
        except OSError:
            names = []
        script = get_script(folder) if "package.json" in names else ""
        if script:
            return script, str(folder)
        if "tsconfig.json" in names:
            return "npx -p typescript tsc --noEmit", str(folder)
        if "Cargo.toml" in names:
            return "cargo check", str(folder)
        if "go.mod" in names:
            return "go vet ./...", str(folder)
        if "pom.xml" in names:
            wrapper = (".\\mvnw.cmd" if is_windows else "./mvnw") if "mvnw" in names else "mvn"
            return f"{wrapper} -q compile", str(folder)
        if "build.gradle" in names or "build.gradle.kts" in names:
            wrapper = (".\\gradlew.bat" if is_windows else "./gradlew") if "gradlew" in names else "gradle"
            return f"{wrapper} classes -q", str(folder)
        if any(re.search(r"\.(sln|csproj|fsproj)$", name, re.I) for name in names):
            return "dotnet build", str(folder)
        if any(name in names for name in ("pyproject.toml", "setup.py", "requirements.txt", "main.py")):
            if any(name in names for name in ("tests", "pytest.ini", "conftest.py")):
                return "python -m pytest -q -x", str(folder)
            break
        if folder.parent == folder:
            break
        folder = folder.parent
    python = list(dict.fromkeys(path for path in files if re.search(r"\.pyi?$", path, re.I)))
    if python:
        return "python -m py_compile " + " ".join(f'"{path}"' for path in python), ""
    js = list(dict.fromkeys(path for path in files if re.search(r"\.[cm]?js$", path, re.I)))
    if js:
        return "; ".join(f'node --check "{path}"' for path in js), ""
    return "", ""


def get_note(turn: Turn) -> str:
    if turn.check:
        return f"`{turn.check[:200]}` failed after your code changes. Fix what fails and run it again. If it failed before your changes too, say so in one line, then finish."
    command, folder = find_check(turn.edited)
    if not command:
        return ""
    where = f" in `{folder}`" if folder else ""
    return f"You changed code but ran no test, build or type check. Run `{command}`{where} (or a closer check for this project), fix what fails, then finish."


def get_codex_usage(path: Path) -> str:
    try:
        from tokens import read_codex

        totals = read_codex(path)
    except (ImportError, OSError):
        return ""
    return f"Tokens this chat: {totals.get_line()}" if totals.out else ""


def get_codex_parts(text: str) -> list[tuple[int, str, str]]:
    parts: list[tuple[int, str, str]] = []
    for match in re.finditer(r"\*\*\* (?:Update|Add) File: (.+?)(?=\\n|[\r\n`\"]|$)", text):
        parts.append((match.start(), "edit", match.group(1).strip()))
    for match in re.finditer(r"\b(?:cmd|command)[\"\']?\s*:\s*(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|`[^`]*`)", text):
        raw = match.group(1)
        try:
            value = json.loads(raw) if raw.startswith('"') else raw[1:-1]
        except ValueError:
            value = raw[1:-1]
        parts.append((match.start(), "run", str(value)))
    return sorted(parts)


def get_output_text(output: Any) -> str:
    if isinstance(output, str):
        return output
    if isinstance(output, list):
        return "\n".join(str(part.get("text") or "") for part in output if isinstance(part, dict))
    return json.dumps(output)


def load_codex_turn(path: Path) -> Turn:
    turn = Turn([], "", False)
    calls: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return turn
    for line in lines:
        try:
            row: Any = json.loads(line)
        except ValueError:
            continue
        body = row.get("payload") if isinstance(row, dict) else None
        if not isinstance(body, dict):
            continue
        kind = body.get("type")
        if row.get("type") == "event_msg" and kind == "user_message":
            turn = Turn([], "", False)
            calls = {}
        if row.get("type") != "response_item":
            continue
        if kind in ("custom_tool_call", "function_call"):
            text = str(body.get("input") or body.get("arguments") or "")
            for _, action, value in get_codex_parts(text):
                if action == "edit" and is_code(value):
                    turn.edited.append(value)
                    turn.check = ""
                    turn.is_passed = False
                elif action == "run" and turn.edited and is_check(value):
                    turn.check = value
                    turn.is_passed = False
                    calls[str(body.get("call_id") or "")] = value
        elif kind in ("custom_tool_call_output", "function_call_output"):
            command = calls.pop(str(body.get("call_id") or ""), "")
            if command and command == turn.check:
                output = get_output_text(body.get("output"))
                turn.is_passed = not re.search(r"Exit code: (?!0\b)-?\d+|Script failed", output)
    return turn


def check_codex(payload: dict[str, Any]) -> dict[str, Any]:
    transcript = str(payload.get("transcript_path") or "")
    if payload.get("agent_id") or not transcript:
        return {}
    usage = get_codex_usage(Path(transcript))
    reply: dict[str, Any] = {"systemMessage": usage} if usage else {}
    if payload.get("stop_hook_active"):
        return reply
    turn = load_codex_turn(Path(transcript))
    if not turn.edited or turn.is_passed:
        return reply
    cwd = str(payload.get("cwd") or "")
    if cwd:
        turn.edited = [str(Path(cwd, path)) for path in turn.edited]
    note = get_note(turn)
    return {**reply, "decision": "block", "reason": f"[check-work] {note}"} if note else reply


def load_agy_turn(path: Path) -> Turn:
    turn = Turn([], "", False)
    is_waiting = False
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return turn
    for line in lines:
        try:
            row: Any = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        kind = row.get("type")
        if kind == "USER_INPUT" and row.get("source") == "USER_EXPLICIT":
            turn = Turn([], "", False)
            is_waiting = False
            continue
        if kind == "GENERIC" and is_waiting:
            code = re.search(r"exited with code (-?\d+)", str(row.get("content") or ""))
            if code:
                turn.is_passed = code.group(1) == "0"
                is_waiting = False
            continue
        for call in row.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            args = call.get("args") if isinstance(call.get("args"), dict) else {}
            name = call.get("name")
            if name in ("edit_file", "write_file", "multi_edit_file") and is_code(str(args.get("Path") or "")):
                turn.edited.append(str(args.get("Path")))
                turn.check = ""
                turn.is_passed = False
                is_waiting = False
            elif name == "run_command" and turn.edited and is_check(str(args.get("CommandLine") or "")):
                turn.check = get_real_command(str(args.get("CommandLine")))
                turn.is_passed = False
                is_waiting = True
    return turn


def check_agy(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("continuationActive") or payload.get("terminationReason") not in (None, "NO_TOOL_CALL"):
        return {}
    transcript = str(payload.get("transcriptPath") or "")
    if not transcript:
        return {}
    turn = load_agy_turn(Path(transcript))
    if not turn.edited or turn.is_passed:
        return {}
    note = get_note(turn)
    return {"decision": "continue", "reason": f"[check-work] {note}"} if note else {}


def main() -> int:
    app = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        payload: Any = json.loads(sys.stdin.read() or "{}")
        reply = (check_codex(payload) if app == "codex" else check_agy(payload)) if isinstance(payload, dict) else {}
    except Exception:
        reply = {}
    sys.stdout.write(json.dumps(reply))
    return 0


if __name__ == "__main__":
    sys.exit(main())
