import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path.home() / ".agent-setup" / "hooks"))
import keys
from budget import get_agy_tokens


def get_families() -> dict[str, tuple[str, tuple[str, ...]]]:
    return {
        "gemini-4-neon": ("Gemini 4 Neon", ("low", "medium", "high", "xhigh")),
        "gemini-4-hydrogen": ("Gemini 4 Hydrogen", ("low", "medium", "high", "xhigh")),
        "gemini-4-carbon": ("Gemini 4 Carbon", ("low", "medium", "high")),
        "claude-opus-5-5": ("Claude Opus 5.5", ("low", "medium", "high")),
        "claude-sonnet-5-5": ("Claude Sonnet 5.5", ("low", "medium", "high")),
    }


def get_rank(level: str) -> int:
    order = ("low", "medium", "high", "xhigh")
    return order.index(level) if level in order else -1


def parse_model(raw: str) -> tuple[str, str] | None:
    text = raw.strip()
    if not text:
        return None
    families = get_families()
    low = text.lower()
    for family, (label, levels) in families.items():
        for level in levels:
            if low == f"{family}-{level}":
                return family, level
        match = re.fullmatch(re.escape(label) + r"\s*\((low|medium|high|xhigh)\)", text, re.I)
        if match and match.group(1).lower() in levels:
            return family, match.group(1).lower()
    return None


def get_display_model(family: str, level: str) -> str:
    info = get_families().get(family)
    if not info:
        return ""
    tags = {"low": "Low", "medium": "Medium", "high": "High", "xhigh": "XHigh"}
    tag = tags.get(level)
    return f"{info[0]} ({tag})" if tag else ""


def get_hash(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8", errors="replace")).hexdigest()[:16]


def get_dir() -> Path:
    return Path(tempfile.gettempdir()) / "agent-setup-effort-fit"


def get_chat_path(conversation_id: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9_-]", "_", conversation_id)[:64] or "default"
    return get_dir() / f"chat-{safe}.json"


def get_pid_path(pid: int) -> Path:
    return get_dir() / f"pid-{pid}.json"


def get_handoff_path(pid: int) -> Path:
    return get_dir() / f"handoff-{pid}.json"


def load_json(path: Path) -> dict[str, Any]:
    try:
        if path.is_file():
            data: Any = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def save_json(path: Path, data: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f"{path.stem}.{os.getpid()}.{time.monotonic_ns()}.tmp")
        temp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        pass


def is_unused() -> bool:
    return (Path.home() / ".agent-setup" / "bin" / "agy.cmd").is_file()


def is_subagent(payload: dict[str, Any], transcript: str) -> bool:
    conversation_id = str(payload.get("conversationId") or "")
    root_id = str(payload.get("rootConversationId") or "")
    if root_id and conversation_id and root_id != conversation_id:
        return True
    if not transcript:
        return False
    path = Path(transcript)
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if not line.strip():
                    continue
                row: Any = json.loads(line)
                if isinstance(row, dict):
                    return row.get("type") == "SYSTEM_MESSAGE" and row.get("source") == "SYSTEM"
                break
    except (OSError, ValueError):
        pass
    return False


def get_last_user_step(transcript: str) -> int | None:
    if not transcript:
        return None
    path = Path(transcript)
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            handle.seek(max(0, size - 65536))
            chunk = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    for line in reversed(chunk.splitlines()):
        if '"USER_EXPLICIT"' not in line:
            continue
        try:
            row: Any = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("type") == "USER_INPUT" and row.get("source") == "USER_EXPLICIT":
            step = row.get("step_index")
            if isinstance(step, int):
                return step
    return None


def has_attachment(prompt: str, transcript: str) -> bool:
    if re.search(r"(^|\s)@\S", prompt):
        return True
    if not transcript:
        return False
    path = Path(transcript)
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            handle.seek(max(0, size - 65536))
            chunk = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return False
    for line in reversed(chunk.splitlines()):
        if '"USER_EXPLICIT"' not in line:
            continue
        try:
            row: Any = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("type") == "USER_INPUT" and row.get("source") == "USER_EXPLICIT":
            if any(row.get(key) for key in ("images", "media", "attachments", "files")):
                return True
            content = str(row.get("content") or "")
            return bool(re.search(r"<IMAGE\b|data:image/|\[image:", content, re.I))
    return False


def clean_user_text(text: str) -> str:
    match = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", text, re.S)
    return (match.group(1) if match else text).strip()


def get_turn_info(transcript: str, current: str) -> tuple[int, bool, list[str], str]:
    if not transcript:
        return 0, False, [], ""
    path = Path(transcript)
    if not path.is_file():
        return 0, False, [], ""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return 0, False, [], ""
    rows: list[dict[str, Any]] = []
    user_indices: list[int] = []
    for line in lines:
        try:
            row: Any = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        rows.append(row)
        if row.get("type") == "USER_INPUT" and row.get("source") == "USER_EXPLICIT":
            user_indices.append(len(rows) - 1)
    asks: list[str] = []
    reply = ""
    current_clean = current.strip()
    for row in rows:
        kind = row.get("type")
        source = row.get("source")
        content = str(row.get("content") or "")
        if kind == "USER_INPUT" and source == "USER_EXPLICIT":
            text = clean_user_text(content)
            if text and text != current_clean:
                asks.append(text[:220])
        elif source == "MODEL" and content.strip():
            reply = content.strip()[-500:]
    prev_errors = 0
    prev_edited = False
    if len(user_indices) >= 2:
        span = rows[user_indices[-2] + 1 : user_indices[-1]]
    elif len(user_indices) == 1:
        span = rows[: user_indices[0]]
    else:
        span = []
    for row in span:
        content = str(row.get("content") or "")
        if row.get("status") == "ERROR" or re.search(r"Command exited with code (?!0\b)-?\d+", content):
            prev_errors += 1
        for call in row.get("tool_calls") or []:
            if isinstance(call, dict) and call.get("name") in ("edit_file", "write_file", "multi_edit_file"):
                prev_edited = True
    return prev_errors, prev_edited, asks[-3:], reply


def get_fast_tier(prompt: str, last_tier: str, is_warm: bool) -> tuple[str, str] | None:
    trimmed = prompt.strip()
    if not trimmed:
        return (last_tier, "continue") if last_tier else None
    if re.match(r"^This session is being continued from a previous conversation\b", trimmed, re.I):
        return last_tier or "normal", "after compact"
    if len(trimmed) <= 40 and re.fullmatch(
        r"(thanks|thank you|thx|ty|nice|cool|great|awesome|perfect|worked|works|lgtm|got it|ok thanks)[.!? ]*",
        trimmed,
        re.I,
    ):
        return "quick", "short ack"
    if is_warm and (
        len(trimmed) < 15
        or re.fullmatch(
            r"(yes|yeah|yep|ok|okay|sure|go ahead|do it|continue|keep going|proceed|sounds good|looks good|lgtm|same|approved?)[.!? ]*",
            trimmed,
            re.I,
        )
    ):
        return last_tier or "normal", "short reply"
    return None


def parse_tier(raw: str) -> str:
    word = raw.lower()
    if word in ("deep", "opus"):
        return "deep"
    if word in ("normal", "sonnet"):
        return "normal"
    if word in ("quick", "haiku"):
        return "quick"
    return ""


def get_judge_prompt(prompt: str, asks: list[str], reply: str) -> str:
    rules = [
        "[agent-setup judge]",
        "You pick the reasoning effort tier for one user turn in a coding chat. Never answer the user.",
        "Reply with exactly two lines:",
        "reason: <few words>",
        "tier: <deep, normal or quick>",
        "",
        "deep: architecture, system design, tradeoffs, brainstorming, planning complex multi-module changes, security/concurrency/protocol/anticheat math or invariants, deep code review, subtle algorithm design, or hard root-cause hunting where a previous fix failed or multiple subsystems interact.",
        "normal: everyday coding, implementing features or an agreed plan (yes/go ahead/do option 2), scoped bug fixes in a known module or feature, refactoring, writing tests, analyzing logs or pasted output, config/script edits, or normal explanations.",
        "quick: typos, single small renames, formatting, tiny one-line edits, running a command/test/build, git status/diff/log, simple lookups, short factual questions (what packet/file/line is it), brief confirmations or short answers (ok/done/c06).",
        "",
        "Default to normal for everyday coding and scoped bug fixes.",
        "Pick deep only when deep multi-step reasoning, subtle root causes, or design tradeoffs truly need extra thinking.",
        "Pick quick for simple lookups, factual questions, commands, and tiny edits.",
    ]
    parts = [*rules, ""]
    if asks:
        parts.append("earlier requests:")
        parts.extend(f"- {ask}" for ask in asks)
    if reply:
        parts.append("last reply:")
        parts.append(reply)
    parts.append(f"new request:\n{prompt[:2000]}")
    return "\n".join(parts)


def ask_judge(prompt: str, asks: list[str], reply: str) -> tuple[str, str] | None:
    agy = shutil.which("agy")
    if not agy:
        return None
    agent = Path.home() / ".gemini" / "config" / "plugins" / "agent-rules" / "agents" / "effort-fit-judge.md"
    extra = ["--agent", "effort-fit-judge", "--disable-slash-commands"] if agent.is_file() else ["--disable-slash-commands"]
    text = get_judge_prompt(prompt, asks, reply)
    command = [agy, *extra, "--model", "gemini-4-hydrogen-low", "--output-format", "json", f"-p={text}"]
    env = {**os.environ, "TOKEN_OPTIMIZER_EFFORT_FIT": "0", "AGY_CLI_DISABLE_AUTO_UPDATE": "true"}
    try:
        run = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            cwd=tempfile.gettempdir(),
            env=env,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        data: Any = json.loads(run.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not isinstance(data, dict):
        return None
    chat = str(data.get("conversation_id") or "")
    if re.fullmatch(r"[0-9a-f-]{36}", chat):
        try:
            subprocess.run(
                [agy, "conversations", "clean", "--yes", chat],
                capture_output=True,
                stdin=subprocess.DEVNULL,
                cwd=tempfile.gettempdir(),
                env=env,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            pass
    answer = str(data.get("response") or "")
    match = re.search(r"tier:\W*(deep|normal|quick|opus|sonnet|haiku)\b", answer, re.I) or re.search(
        r"\b(deep|normal|quick|opus|sonnet|haiku)\b", answer, re.I
    )
    tier = parse_tier(match.group(1)) if match else ""
    if not tier:
        return None
    why_match = re.search(r"reason:\s*(.+)", answer, re.I)
    why = why_match.group(1).strip()[:48] if why_match else ""
    return tier, why


def pick_target(
    tier: str,
    ceiling: str,
    current: str,
    is_warm: bool,
    prev_errors: int,
    prev_edited: bool,
) -> str:
    if tier == "quick":
        target = "low"
    elif tier == "normal":
        target = "medium"
    else:
        target = ceiling
    if get_rank(target) > get_rank(ceiling):
        target = ceiling
    if current == "low" and (prev_errors >= 1 or prev_edited) and get_rank(target) < get_rank("medium"):
        target = "medium"
    if current == "medium" and prev_errors >= 2 and get_rank(target) < get_rank(ceiling):
        target = ceiling
    if is_warm and get_rank(target) <= get_rank(current):
        return current
    return target


def restore_settings(settings_path: Path, expected_model: str, before_model: str, before_mtime: int) -> None:
    if not before_model or before_model == expected_model:
        return
    deadline = time.monotonic() + 2.5
    while time.monotonic() < deadline:
        try:
            stat = settings_path.stat()
            live = load_json(settings_path)
        except OSError:
            live = {}
            stat = None
        if live.get("model") == expected_model:
            live["model"] = before_model
            try:
                temp = settings_path.with_name(f"{settings_path.stem}.{os.getpid()}.{time.monotonic_ns()}.tmp")
                temp.write_text(json.dumps(live, indent=2) + "\n", encoding="utf-8")
                os.replace(temp, settings_path)
            except OSError:
                pass
            return
        if stat is not None and stat.st_mtime_ns != before_mtime and live.get("model") != expected_model:
            return
        time.sleep(0.05)


def run_apply(pid: int, task_file: str) -> int:
    path = Path(task_file)
    task = load_json(path)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
    level = str(task.get("level") or "")
    prompt = str(task.get("prompt") or "")
    expected_model = str(task.get("expected_model") or "")
    settings_path = Path(str(task.get("settings_path") or Path.home() / ".gemini" / "antigravity-cli" / "settings.json"))
    if not level or not prompt or not keys.attach(pid):
        return 1
    time.sleep(0.3)
    if task.get("clear"):
        keys.wait_idle(20)
        keys.type_text(keys.get_keys("/clear"))
        time.sleep(0.8)
    keys.wait_idle(20)
    before_model = str(load_json(settings_path).get("model") or "")
    try:
        before_mtime = settings_path.stat().st_mtime_ns
    except OSError:
        before_mtime = 0
    keys.type_text(keys.get_keys(f"/effort {level}"))
    restore_settings(settings_path, expected_model, before_model, before_mtime)
    time.sleep(0.4)
    keys.wait_idle(20)
    keys.type_text(keys.get_keys(prompt))
    return 0


def start_apply(pid: int, task: dict[str, Any]) -> bool:
    folder = get_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"apply-{pid}-{time.time_ns()}.json"
        path.write_text(json.dumps(task), encoding="utf-8")
    except OSError:
        return False
    if keys.launch([sys.executable, "-B", str(Path(__file__).resolve()), "apply", str(pid), str(path)]):
        return True
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
    return False


def sync_ceiling(
    state: dict[str, Any],
    pid_state: dict[str, Any],
    family: str,
    current: str,
) -> tuple[str, bool]:
    is_changed = False
    if state.get("family") == family and state.get("ceiling"):
        ceiling = str(state["ceiling"])
        last_set = str(state.get("last_set") or "")
        if last_set and current != last_set:
            ceiling = current
            state["ceiling"] = ceiling
            state["last_set"] = current
            is_changed = True
    elif pid_state.get("family") == family and pid_state.get("ceiling") and pid_state.get("last_set") == current:
        ceiling = str(pid_state["ceiling"])
        state["family"] = family
        state["ceiling"] = ceiling
        state["last_set"] = current
        is_changed = True
    else:
        ceiling = current
        state["family"] = family
        state["ceiling"] = ceiling
        state["last_set"] = current
        is_changed = True
    return ceiling, is_changed


def get_reply(raw: str) -> dict[str, Any]:
    if os.name != "nt" or os.environ.get("TOKEN_OPTIMIZER_EFFORT_FIT", "").strip() == "0":
        return {}
    if not raw.strip():
        return {}
    try:
        payload: Any = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(payload, dict):
        return {}
    if payload.get("invocationNum") not in (None, 0):
        return {}
    conversation_id = str(payload.get("conversationId") or "")
    transcript = str(payload.get("transcriptPath") or "")
    prompt = str(payload.get("lastUserInput") or "")
    if not conversation_id or not prompt or prompt.startswith("[agent-setup judge]"):
        return {}
    if is_unused() or is_subagent(payload, transcript):
        return {}
    trimmed = prompt.strip()
    if not trimmed or trimmed.startswith(("+", "/")) or len(prompt) > 5500 or has_attachment(prompt, transcript):
        return {}
    parsed = parse_model(str(payload.get("modelName") or ""))
    if parsed is None:
        return {}
    family, current = parsed
    pid = keys.find_app("agy.exe")
    if not pid or keys.is_gui(pid):
        return {}
    digest = get_hash(prompt)
    user_step = get_last_user_step(transcript)
    chat_path = get_chat_path(conversation_id)
    pid_path = get_pid_path(pid)
    handoff_path = get_handoff_path(pid)
    state = load_json(chat_path)
    pid_state = load_json(pid_path)
    handoff = load_json(handoff_path)
    if handoff and time.time() - float(handoff.get("ts") or 0) <= 60 and handoff.get("digest") == digest:
        try:
            handoff_path.unlink(missing_ok=True)
        except OSError:
            pass
        state["family"] = str(handoff.get("family") or family)
        state["ceiling"] = str(handoff.get("ceiling") or current)
        state["last_set"] = current
        state["last_tier"] = str(handoff.get("tier") or "")
        state["last_prompt"] = digest
        if user_step is not None:
            state["last_user_step"] = user_step
        save_json(chat_path, state)
        save_json(pid_path, {"family": state["family"], "ceiling": state["ceiling"], "last_set": current})
        return {}
    if state.get("pending_digest") == digest:
        state["pending_digest"] = ""
        state["last_set"] = current
        state["last_prompt"] = digest
        if user_step is not None:
            state["last_user_step"] = user_step
        save_json(chat_path, state)
        save_json(pid_path, {"family": state.get("family") or family, "ceiling": state.get("ceiling") or current, "last_set": current})
        return {}
    ceiling, is_changed = sync_ceiling(state, pid_state, family, current)
    if get_rank("medium") >= get_rank(ceiling):
        if is_changed:
            save_json(chat_path, state)
            save_json(pid_path, {"family": family, "ceiling": ceiling, "last_set": current})
        return {}
    is_new_prompt = (
        state.get("last_user_step") != user_step if user_step is not None else state.get("last_prompt") != digest
    )
    if not is_new_prompt:
        if is_changed:
            save_json(chat_path, state)
        return {}
    tokens = get_agy_tokens(conversation_id, transcript)
    is_warm = tokens >= 20000
    if is_warm and get_rank(current) >= get_rank(ceiling):
        state["last_prompt"] = digest
        if user_step is not None:
            state["last_user_step"] = user_step
        save_json(chat_path, state)
        save_json(pid_path, {"family": family, "ceiling": ceiling, "last_set": current})
        return {}
    if not keys.can_attach(pid):
        return {}
    prev_errors, prev_edited, asks, reply = get_turn_info(transcript, prompt)
    last_tier = str(state.get("last_tier") or "")
    fast = get_fast_tier(prompt, last_tier, is_warm)
    if fast is not None:
        picked = fast
    elif is_warm and current == "medium" and prev_errors >= 2:
        picked = ("deep", "escalated after errors")
    else:
        picked = ask_judge(prompt, asks, reply)
    if picked is None:
        state["last_prompt"] = digest
        if user_step is not None:
            state["last_user_step"] = user_step
        save_json(chat_path, state)
        save_json(pid_path, {"family": family, "ceiling": ceiling, "last_set": current})
        return {}
    tier, why = picked
    target = pick_target(tier, ceiling, current, is_warm, prev_errors, prev_edited)
    state["last_tier"] = tier
    if target == current:
        state["last_prompt"] = digest
        if user_step is not None:
            state["last_user_step"] = user_step
        save_json(chat_path, state)
        save_json(pid_path, {"family": family, "ceiling": ceiling, "last_set": current})
        return {}
    should_clear = tokens == 0 and int(payload.get("initialNumSteps") or 0) <= 2
    expected_model = get_display_model(family, target)
    task = {
        "clear": should_clear,
        "level": target,
        "expected_model": expected_model,
        "prompt": prompt,
        "settings_path": str(Path.home() / ".gemini" / "antigravity-cli" / "settings.json"),
    }
    if not start_apply(pid, task):
        state["last_prompt"] = digest
        if user_step is not None:
            state["last_user_step"] = user_step
        save_json(chat_path, state)
        return {}
    if should_clear:
        save_json(
            handoff_path,
            {"family": family, "ceiling": ceiling, "tier": tier, "digest": digest, "ts": time.time()},
        )
    else:
        state["pending_digest"] = digest
        state["last_set"] = target
        save_json(chat_path, state)
    save_json(pid_path, {"family": family, "ceiling": ceiling, "last_set": target})
    note = f" ({why})" if why else ""
    reason = f"[Effort Fit] Switching effort {current} -> {target}{note} and sending your prompt."
    return {
        "injectSteps": [{"errorMessage": {"userMessage": reason}}],
        "terminationBehavior": "terminate",
    }


def main() -> int:
    if len(sys.argv) == 4 and sys.argv[1] == "apply" and sys.argv[2].isdigit():
        return run_apply(int(sys.argv[2]), sys.argv[3])
    try:
        reply = get_reply(sys.stdin.read())
    except Exception:
        reply = {}
    sys.stdout.write(json.dumps(reply))
    return 0


if __name__ == "__main__":
    sys.exit(main())
