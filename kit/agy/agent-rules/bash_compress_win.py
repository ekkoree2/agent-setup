import base64
import hashlib
import html
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path.home() / ".agent-setup" / "hooks"))
try:
    import budget
except ImportError:
    budget = None


def split_windows(command: str) -> list[str]:
    tokens = shlex.split(command, posix=False)
    cleaned: list[str] = []
    for token in tokens:
        if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"'):
            cleaned.append(token[1:-1])
        else:
            cleaned.append(token)
    return cleaned


def quote_ps(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def get_git_subcmd(tokens: list[str]) -> str:
    idx = 1
    while idx < len(tokens):
        part = tokens[idx]
        if part in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
            idx += 2
            continue
        if part.startswith("-"):
            idx += 1
            continue
        return part.lower()
    return ""


def get_subcmd(tokens: list[str]) -> str:
    idx = 1
    while idx < len(tokens):
        part = tokens[idx]
        if part.startswith(("-", "+")):
            idx += 1
            continue
        return part.lower()
    return ""


def get_py_vars(command: str) -> set[str]:
    cleaned = strip_here_strings(command)
    found: set[str] = set()
    for match in re.finditer(r"(\$\w+)\s*=\s*(?:[\"'][^\"']*\.py[\"']|join-path\b[^\r\n;|]*[\"'][^\"']*\.py[\"'])", cleaned, re.I):
        if "bash_compress_win.py" not in match.group(0).lower():
            found.add(match.group(1).lower())
    return found


def is_python_non_interactive(tokens: list[str], py_vars: set[str] | None = None) -> bool:
    for part in tokens[1:]:
        if part in ("-c", "-m", "-"):
            return True
        low = part.lower()
        if low.endswith(".py") and "bash_compress_win.py" not in low:
            return True
        if py_vars and low in py_vars:
            return True
    return False


def is_js_non_interactive(tokens: list[str]) -> bool:
    for part in tokens[1:]:
        low = part.lower()
        if low in ("-e", "--eval", "-p", "--print", "--check", "--test", "run", "test", "build", "check", "lint", "--version", "-v", "--help", "-h"):
            return True
        if low.endswith((".js", ".mjs", ".cjs", ".ts", ".tsx")):
            return True
    return False


def is_ps_non_interactive(tokens: list[str]) -> bool:
    return any(part.lower() in ("-command", "-c", "-encodedcommand", "-enc", "-ec", "-file", "-f") for part in tokens[1:])


def is_cli_non_interactive(head: str, tokens: list[str]) -> bool:
    args = [part.lower() for part in tokens[1:]]
    if head == "codex":
        return (len(args) == 1 and args[0] in ("--version", "-v", "--help", "-h")) or (
            len(args) == 2 and args[0] == "exec" and args[1] in ("--help", "-h")
        )
    if head == "claude":
        return any(arg in ("plugin", "--version", "-v", "--help", "-h", "-p", "--print") for arg in args)
    if head == "agy":
        return any(
            arg in ("models", "plugin", "mcp", "conversations", "--version", "-v", "--help", "-h", "-p")
            or arg.startswith("-p=")
            for arg in args
        )
    return False


def is_allowed(tokens: list[str], py_vars: set[str] | None = None) -> bool:
    if not tokens:
        return False
    head = Path(tokens[0]).stem.lower()
    if head == "git":
        return get_git_subcmd(tokens) in (
            "status",
            "diff",
            "log",
            "show",
            "branch",
            "stash",
            "fetch",
            "pull",
            "push",
            "blame",
            "grep",
            "ls-files",
        )
    if head in ("npm", "pnpm", "yarn", "mvn", "mvnw", "gradle", "gradlew", "cargo", "go", "dotnet", "pip", "pip3", "uv"):
        return get_subcmd(tokens) in (
            "test",
            "build",
            "check",
            "lint",
            "run",
            "install",
            "ci",
            "compile",
            "package",
            "verify",
            "vet",
            "clippy",
            "list",
            "outdated",
            "audit",
            "clean",
            "test-compile",
            "tasks",
            "dependencies",
            "tree",
            "info",
            "show",
            "fmt",
            "format",
        )
    if head in ("python", "python3", "py"):
        return is_python_non_interactive(tokens, py_vars)
    if head in ("node", "bun", "deno"):
        return is_js_non_interactive(tokens)
    if head in ("powershell", "pwsh"):
        return is_ps_non_interactive(tokens)
    if head in ("claude", "agy", "codex"):
        return is_cli_non_interactive(head, tokens)
    return head in (
        "pytest",
        "javac",
        "javap",
        "jar",
        "jps",
        "jstack",
        "rg",
        "findstr",
        "ruff",
        "mypy",
        "pyright",
        "flake8",
        "eslint",
        "tsc",
        "jest",
        "vitest",
        "npx",
        "bunx",
        "pnpx",
        "uvx",
        "tsx",
        "select-string",
        "select-object",
        "sort-object",
        "where-object",
        "foreach-object",
        "measure-object",
        "format-table",
        "format-list",
        "out-string",
        "write-host",
        "write-output",
        "new-object",
        "test-path",
        "get-item",
        "get-childitem",
        "gci",
        "get-content",
        "gc",
        "cat",
        "type",
        "dir",
        "ls",
        "tree",
        "head",
        "tail",
        "grep",
        "find",
        "wc",
        "du",
        "where",
        "sqlite3",
        "curl",
        "invoke-restmethod",
        "irm",
        "invoke-webrequest",
        "iwr",
        "gh",
        "docker",
        "kubectl",
        "tasklist",
        "netstat",
    )


def resolve_exe(name: str, cwd: Path) -> str:
    if "/" in name or "\\" in name:
        base = Path(name)
        if not base.is_absolute():
            base = cwd / base
        candidates = [base] if base.suffix else [base, base.with_suffix(".exe"), base.with_suffix(".cmd"), base.with_suffix(".bat")]
        for path in candidates:
            if path.is_file():
                return str(path.resolve())
        return ""
    found = shutil.which(name)
    if not found:
        return ""
    if found.lower().endswith((".exe", ".cmd", ".bat")):
        return found
    for ext in (".exe", ".cmd", ".bat"):
        alt = Path(found + ext)
        if alt.is_file():
            return str(alt)
    return ""


def strip_here_strings(command: str) -> str:
    cleaned = re.sub(r"@'[ \t]*\r?\n[\s\S]*?\r?\n'@", '""', command)
    return re.sub(r'@"[ \t]*\r?\n[\s\S]*?\r?\n"@', '""', cleaned)


def split_ps_chunks(command: str) -> list[str]:
    text = strip_here_strings(command)
    chunks: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    idx = 0
    size = len(text)
    while idx < size:
        ch = text[idx]
        if in_single:
            buf.append(ch)
            if ch == "'":
                if idx + 1 < size and text[idx + 1] == "'":
                    buf.append("'")
                    idx += 2
                    continue
                in_single = False
            idx += 1
            continue
        if in_double:
            buf.append(ch)
            if ch == "`" and idx + 1 < size:
                buf.append(text[idx + 1])
                idx += 2
                continue
            if ch == '"':
                in_double = False
            idx += 1
            continue
        if ch == "'":
            in_single = True
            buf.append(ch)
        elif ch == '"':
            in_double = True
            buf.append(ch)
        elif ch in ";|\n\r":
            part = "".join(buf).strip()
            if part:
                chunks.append(part)
            buf = []
        else:
            buf.append(ch)
        idx += 1
    part = "".join(buf).strip()
    if part:
        chunks.append(part)
    return chunks


def get_ps_segments(command: str) -> list[list[str]]:
    segments: list[list[str]] = []
    for raw_part in split_ps_chunks(command):
        expanded: list[str] = []
        loop_match = re.match(r"^(?:foreach)\s*\(\s*\$\w+\s+in\s+(.+?)\)\s*\{(.*)$", raw_part, re.I)
        if loop_match:
            expanded.append(loop_match.group(1).strip())
            body = loop_match.group(2).strip().rstrip("}").strip()
            if body:
                expanded.append(body)
        else:
            expanded.append(raw_part)
        for chunk in expanded:
            part = chunk.strip().lstrip("{").rstrip("}").strip()
            if not part:
                continue
            if part.startswith("&"):
                part = part[1:].strip()
            try:
                tokens = split_windows(part)
            except ValueError:
                tokens = part.split()
            if tokens and tokens[0].startswith("$") and len(tokens) >= 3 and tokens[1] == "=":
                tokens = tokens[2:]
                if tokens and tokens[0].startswith("("):
                    tokens[0] = tokens[0].lstrip("(")
            if tokens:
                segments.append(tokens)
    return segments


def should_wrap_ps(command: str) -> bool:
    if len(command) > 8000 or "bash_compress_win.py" in command.lower():
        return False
    blocked = {
        "ssh",
        "vim",
        "nvim",
        "nano",
        "less",
        "more",
        "cmd",
        "start",
        "start-process",
        "explorer",
        "code",
        "notepad",
        "read-host",
        "pause",
        "enter-pssession",
    }
    py_vars = get_py_vars(command)
    has_allowed = False
    for tokens in get_ps_segments(command):
        head = Path(tokens[0]).stem.lower()
        if head in blocked:
            return False
        if head in ("powershell", "pwsh") and not is_ps_non_interactive(tokens):
            return False
        if head in ("claude", "agy", "codex") and not is_cli_non_interactive(head, tokens):
            return False
        if is_allowed(tokens, py_vars):
            has_allowed = True
    return has_allowed


def decode_clixml_block(match: re.Match[str]) -> str:
    body = re.sub(r'<Obj S="progress"[\s\S]*?</Obj>', "", match.group(0))
    pieces: list[str] = []
    for item in re.finditer(r'<S S="(?:Error|Warning|Verbose|Debug|Information|Output)">([\s\S]*?)</S>', body):
        text = html.unescape(item.group(1))
        text = re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m.group(1), 16)), text)
        if text:
            pieces.append(text)
    if not pieces:
        return ""
    joined = "".join(pieces)
    return joined if joined.endswith("\n") else joined + "\n"


def clean_text(raw: str) -> tuple[str, bool]:
    no_clixml = re.sub(r"(?m)^#< CLIXML\r?\n<Objs[^>]*>[\s\S]*?</Objs>\r?\n?", decode_clixml_block, raw)
    no_ansi = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", no_clixml)
    lines: list[str] = []
    blank = 0
    prev: str | None = None
    repeat = 0
    was_line_trimmed = False

    def flush() -> None:
        nonlocal repeat
        if repeat > 1:
            lines.append(f"... (repeated {repeat}x)")
        elif repeat == 1 and prev is not None:
            lines.append(prev)
        repeat = 0

    for piece in no_ansi.replace("\r\n", "\n").split("\n"):
        piece = piece.rstrip("\r")
        if "\r" in piece:
            piece = piece.rsplit("\r", 1)[-1]
        line = piece.rstrip()
        if not line:
            flush()
            prev = None
            blank += 1
            if blank <= 1:
                lines.append("")
            continue
        blank = 0
        if len(line) > 600:
            omitted = len(line) - 550
            line = f"{line[:400]} ... [{omitted} chars] ... {line[-150:]}"
            was_line_trimmed = True
        if line == prev:
            repeat += 1
            continue
        flush()
        lines.append(line)
        prev = line
    flush()
    return "\n".join(lines).strip(), was_line_trimmed


def prune_spills(folder: Path) -> None:
    try:
        files = sorted(folder.glob("*.txt"), key=lambda path: path.stat().st_mtime)
        if len(files) <= 40:
            return
        for old in files[:-40]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def spill_raw(label: str, raw: str) -> str:
    raw = raw.replace("\x00", " ")
    folder = Path(tempfile.gettempdir()) / "agent-setup-cmd-out"
    digest = hashlib.sha256(f"{label}|{raw}".encode("utf-8", errors="replace")).hexdigest()[:16]
    path = folder / f"{digest}.txt"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(raw, encoding="utf-8", errors="replace")
        prune_spills(folder)
        return str(path)
    except OSError:
        return ""


def emit_output(label: str, stdout: str, stderr: str, limit: int, exit_code: int = 0) -> None:
    parts = [part for part in (stdout, stderr) if part]
    raw = "\n".join(parts).replace("\x00", " ")
    text, was_line_trimmed = clean_text(raw)
    if exit_code:
        limit = max(limit, 6000)
    is_long = len(text) > limit + (2000 if exit_code else 1000)
    if is_long or was_line_trimmed:
        saved = spill_raw(label, raw)
        if not saved:
            text = raw
        else:
            if is_long:
                if budget:
                    text = budget.trim(text, limit)
                else:
                    side = int(limit * 0.45)
                    text = f"{text[:side]}\n... [trimmed] ...\n{text[-side:]}"
            text = f"{text}\n\n... [full output: {saved}] ..."
    if text:
        sys.stdout.write(text + "\n")
        sys.stdout.flush()


def run_wrapped(tokens: list[str], limit: int) -> int:
    if not tokens:
        return 1
    exe = resolve_exe(tokens[0], Path.cwd())
    if not exe:
        command = tokens
    elif exe.lower().endswith((".cmd", ".bat")):
        command = ["cmd.exe", "/d", "/c", exe, *tokens[1:]]
    else:
        command = [exe, *tokens[1:]]
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as error:
        sys.stderr.write(f"{error}\n")
        return 127
    emit_output(str(tokens), result.stdout or "", result.stderr or "", limit, result.returncode)
    return int(result.returncode)


def run_ps(encoded: str, limit: int) -> int:
    try:
        command = base64.b64decode(encoded.encode("ascii")).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return 1
    script = (
        "$ProgressPreference = 'SilentlyContinue'\n"
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)\n"
        "$OutputEncoding = [System.Text.UTF8Encoding]::new($false)\n"
        "$global:LASTEXITCODE = 0\n"
        f"{command}\n"
        "$__ok = $?\n"
        "if ($null -ne $LASTEXITCODE -and $LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n"
        "if (-not $__ok) { exit 1 }\n"
    )
    ps_b64 = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", ps_b64],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as error:
        sys.stderr.write(f"{error}\n")
        return 127
    emit_output(command, result.stdout or "", result.stderr or "", limit, result.returncode)
    return int(result.returncode)


def get_reply(raw: str) -> dict[str, Any]:
    if os.name != "nt":
        return {"decision": "ask"}
    if os.environ.get("TOKEN_OPTIMIZER_BASH_COMPRESS", "").strip() == "0":
        return {"decision": "ask"}
    if not raw.strip():
        return {"decision": "ask"}
    try:
        data: Any = json.loads(raw)
    except ValueError:
        return {"decision": "ask"}
    if not isinstance(data, dict):
        return {"decision": "ask"}
    call = data.get("toolCall")
    if not isinstance(call, dict) or call.get("name") != "run_command":
        return {"decision": "ask"}
    args = call.get("args")
    if not isinstance(args, dict) or args.get("IsDaemon"):
        return {"decision": "ask"}
    command = args.get("CommandLine")
    if not isinstance(command, str) or not command.strip():
        return {"decision": "ask"}
    if "bash_compress_win.py" in command.lower():
        return {"decision": "ask"}
    cwd_raw = str(data.get("cwd") or "")
    cwd = Path(cwd_raw) if cwd_raw else Path.cwd()
    script_path = str(Path(__file__).resolve())
    limit = str(budget.scale(budget.get_agy_fill(data), 2400, 1500) if budget else 1500)
    if not any(ch in command for ch in "$`;|&><(){}*?\n\r"):
        try:
            tokens = split_windows(command)
        except ValueError:
            tokens = []
        if is_allowed(tokens):
            exe = resolve_exe(tokens[0], cwd)
            if exe:
                parts = [sys.executable, "-B", script_path, "run", limit, *tokens]
                rewritten = "& " + " ".join(quote_ps(part) for part in parts) + "; exit $LASTEXITCODE"
                return {"decision": "ask", "overwrite": {"CommandLine": rewritten}}
    if should_wrap_ps(command):
        encoded = base64.b64encode(command.encode("utf-8")).decode("ascii")
        parts = [sys.executable, "-B", script_path, "ps", limit, encoded]
        rewritten = "& " + " ".join(quote_ps(part) for part in parts) + "; exit $LASTEXITCODE"
        return {"decision": "ask", "overwrite": {"CommandLine": rewritten}}
    return {"decision": "ask"}


def main() -> int:
    if len(sys.argv) >= 4 and sys.argv[1] == "run" and sys.argv[2].isdigit():
        return run_wrapped(sys.argv[3:], int(sys.argv[2]))
    if len(sys.argv) == 4 and sys.argv[1] == "ps" and sys.argv[2].isdigit():
        return run_ps(sys.argv[3], int(sys.argv[2]))
    try:
        reply = get_reply(sys.stdin.read())
    except Exception:
        reply = {"decision": "ask"}
    sys.stdout.write(json.dumps(reply))
    return 0


if __name__ == "__main__":
    sys.exit(main())
