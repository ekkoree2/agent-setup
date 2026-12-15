import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path.home() / ".agent-setup" / "hooks"))
try:
    import budget
except ImportError:
    budget = None


def format_tokens(amount: int) -> str:
    if amount >= 1_000_000:
        return f"{amount / 1_000_000:.1f}M"
    if amount >= 10_000:
        return f"{round(amount / 1000)}k"
    if amount >= 1000:
        return f"{amount / 1000:.1f}k"
    return str(amount)


def get_state_path(conversation_id: str) -> Path:
    return Path(tempfile.gettempdir()) / "agent-setup-usage-state" / f"{conversation_id}.json"


def load_state(path: Path) -> dict[str, Any]:
    try:
        if path.is_file():
            data: Any = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError, TypeError):
        pass
    return {}


def save_state(path: Path, state: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        pass


def get_reply(raw: str) -> dict[str, Any]:
    if os.environ.get("AGY_CLI_AUTO_COMPACT_OVERRIDE"):
        return {}
    if not raw.strip():
        return {}
    payload: Any = json.loads(raw)
    if not isinstance(payload, dict):
        return {}
    if not str(payload.get("lastUserInput") or "").strip():
        return {}
    conversation_id = str(payload.get("conversationId") or "")
    if not re.fullmatch(r"[0-9a-f-]{1,64}", conversation_id):
        return {}
    if budget is None:
        return {}
    ctx = budget.get_agy_tokens(conversation_id, str(payload.get("transcriptPath") or ""))
    if ctx <= 0:
        return {}
    state_path = get_state_path(conversation_id)
    state = load_state(state_path)
    prev_ctx = int(state.get("ctx") or 0)
    warned: list[int] = [int(mark) for mark in state.get("warned") or []]
    if ctx < 100_000 or (prev_ctx >= 100_000 and ctx < prev_ctx - 25_000):
        warned = []
    state["ctx"] = ctx
    mark = next((limit for limit in (185_000, 150_000, 120_000) if ctx >= limit and limit not in warned), 0)
    if not mark:
        state["warned"] = warned
        save_state(state_path, state)
        return {}
    warned = sorted({*warned, *(limit for limit in (120_000, 150_000, 185_000) if limit <= mark)})
    state["warned"] = warned
    save_state(state_path, state)
    note = "Approaching 200k 2x cost tier; " if mark >= 185_000 else ""
    line = (
        f"[Usage] Context hit {format_tokens(ctx)}. "
        f"{note}Finish the current step and end the turn. The chat compacts itself on the next message."
    )
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": line,
                }
            }
        ]
    }


def main() -> int:
    try:
        reply = get_reply(sys.stdin.read())
    except Exception:
        reply = {}
    sys.stdout.write(json.dumps(reply))
    return 0


if __name__ == "__main__":
    sys.exit(main())
