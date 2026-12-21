import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

sys.path.insert(0, str(Path.home() / ".agent-setup" / "hooks"))
try:
    import budget
except ImportError:
    budget = None


def get_key(item: dict[str, Any], names: tuple[str, ...]) -> str:
    for name in names:
        if name in item:
            return name
    return names[0]


def is_lite_task(role: str, prompt: str) -> bool:
    if len(prompt) > 900:
        return False
    text = f"{role} {prompt}".lower()
    if re.search(
        r"\b(architect\w*|security|concurren\w*|refactor\w*|audit\w*|all files|broad|deep|multi[- ]file|codebase|across|implement\w*|migration\w*|diagnos\w*|root cause|complex|fix\w*|write|build|design|review|compare|trace|explain how)\b",
        text,
    ):
        return False
    return bool(
        re.search(
            r"\b(greps?|lookups?|single[- ]file|log checks?|quick checks?|find lines?|find where|find all|search for|line numbers?|list files?|locate|check if|check whether|where is|which file|inspect logs?|count|status|diff|one file|version|schema|flags|options|imports|usages|references)\b",
            text,
        )
    )


def has_budget_note(prompt: str) -> bool:
    return bool(
        re.search(
            r"(\[budget:|under\s+\d[\d,]*\s*(chars?|characters?|words?|lines?)|max\s+\d[\d,]*\s*(chars?|words?|lines?)|<=?\s*\d[\d,]*\s*(chars?|words?|lines?))",
            prompt,
            re.I,
        )
    )


def is_gateway() -> bool:
    host = urlsplit(os.environ.get("GOOGLE_GEMINI_BASE_URL", "").strip()).hostname
    return (host or "").lower() in ("127.0.0.1", "localhost", "::1")


def pick_model(kind: str, role: str, prompt: str) -> str:
    if kind == "advisor":
        return "pro"
    if kind != "research":
        return ""
    if is_lite_task(role, prompt):
        return "flash_lite"
    return "flash"


def update_item(item: dict[str, Any], cap: int, gateway: bool = False) -> dict[str, Any] | None:
    kind = str(item.get(get_key(item, ("TypeName", "typeName", "type_name")), ""))
    if kind == "image-generator":
        return None
    changes: dict[str, Any] = {}
    model_key = get_key(item, ("Model", "model"))
    model = item.get(model_key)
    role = str(item.get(get_key(item, ("Role", "role")), ""))
    prompt_key = get_key(item, ("Prompt", "prompt"))
    prompt = str(item.get(prompt_key, ""))
    picked = pick_model(kind, role, prompt)
    if gateway and picked in ("flash", "flash_lite"):
        picked = ""
    if (not model or model == "inherit") and picked:
        changes[model_key] = picked
    elif gateway and isinstance(model, str) and model.strip().lower() in ("flash", "flash_lite"):
        changes[model_key] = "inherit"
    elif not gateway and model == "flash" and picked == "flash_lite":
        changes[model_key] = picked
    if prompt and not has_budget_note(prompt):
        changes[prompt_key] = f"{prompt}\n\n[Budget: keep the final reply under {cap} chars; use compact bullets with exact paths and line numbers, no raw file dumps.]"
    if not changes:
        return None
    return {**item, **changes}


def get_reply(raw: str) -> dict[str, Any]:
    if not raw.strip():
        return {"decision": "allow"}
    try:
        data: Any = json.loads(raw)
    except json.JSONDecodeError:
        return {"decision": "allow"}
    if not isinstance(data, dict):
        return {"decision": "allow"}
    call = data.get("toolCall")
    if not isinstance(call, dict) or call.get("name") != "invoke_subagent":
        return {"decision": "allow"}
    args = call.get("args")
    if not isinstance(args, dict):
        return {"decision": "allow"}
    cap = budget.scale(budget.get_agy_fill(data), 3500, 1500) if budget else 2000
    gateway = is_gateway()
    if isinstance(args.get("Subagents"), list):
        items: list[Any] = []
        is_changed = False
        for entry in args["Subagents"]:
            updated = update_item(entry, cap, gateway) if isinstance(entry, dict) else None
            if updated is not None:
                items.append(updated)
                is_changed = True
            else:
                items.append(entry)
        if is_changed:
            return {"decision": "allow", "overwrite": {"Subagents": items}}
        return {"decision": "allow"}
    updated = update_item(args, cap, gateway)
    if updated is None:
        return {"decision": "allow"}
    overwrite = {key: value for key, value in updated.items() if args.get(key) != value}
    if not overwrite:
        return {"decision": "allow"}
    return {"decision": "allow", "overwrite": overwrite}


def main() -> int:
    try:
        reply = get_reply(sys.stdin.read())
    except Exception:
        reply = {"decision": "allow"}
    sys.stdout.write(json.dumps(reply))
    return 0


if __name__ == "__main__":
    sys.exit(main())
