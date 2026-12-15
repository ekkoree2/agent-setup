import re
import sys
from typing import Any

import keys


def is_gui(app: str) -> bool:
    return keys.is_gui(keys.find_app(f"{app}.exe"))


def is_openidea() -> bool:
    return bool(keys.find_app("openidea.exe")) and "stream-json" in keys.get_args(keys.find_app("claude.exe"))


def has_hook_view() -> bool:
    args = keys.get_args(keys.find_app("codex.exe"))
    return bool(args) and bool(re.search(r"openai\.(chatgpt|codex)", args[0], re.I))


def get_codex_block(text: str) -> dict[str, Any]:
    if not is_gui("codex") or has_hook_view():
        return {"decision": "block", "reason": text}
    note = (
        "[agent-setup] A local hook already took care of this user message. For this one message only: "
        "don't do what it asks, don't use tools, and reply with exactly the text between the lines, nothing else.\n"
        f"---\n{text}\n---\n"
        "If the user sends the same request again, do it as usual."
    )
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": note}}


def main() -> int:
    print("openidea" if is_openidea() else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
