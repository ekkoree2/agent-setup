import json
import re
import secrets
from typing import Any

from src.network.convert import get_json


def get_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts: list[str] = []
    for block in content or []:
        if block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
        else:
            parts.append("[image not sent]")
    return "\n".join(parts)


def get_tool_rules(tools: list[dict[str, Any]], choice: str) -> str:
    lines = [
        "You are the model inside a coding agent on the user's pc. You cannot run tools yourself, the agent runs them for you.",
        "To call tools, end your reply with exactly one block like this and nothing after it:",
        "```tool_calls",
        '[{"name": "tool_name", "args": {"arg": "value"}}]',
        "```",
        "Rules: the block is strict JSON (double quotes, \\n inside strings, no comments). You may call several tools in one block.",
        "Never write tool results yourself, they come back in the next message. When the task is done, reply with no block.",
    ]
    if choice == "required":
        lines.append("You must call at least one tool now.")
    lines.append("Tools (name: description, then JSON schema of args):")
    for tool in tools:
        function: dict[str, Any] = tool["function"]
        lines.append(f"- {function['name']}: {function.get('description', '')}\n  {get_json(function.get('parameters') or {})}")
    return "\n".join(lines)


def get_prompt(request: dict[str, Any]) -> str:
    tools: list[dict[str, Any]] = request.get("tools") or []
    choice = str(request.get("tool_choice") or "")
    system: list[str] = []
    chat: list[str] = []
    names: dict[str, str] = {}
    for message in request.get("messages") or []:
        role = message.get("role")
        text = get_text(message.get("content"))
        if role == "system":
            system.append(text)
        elif role == "user":
            chat.append(f"[user]\n{text}")
        elif role == "assistant":
            calls = []
            for call in message.get("tool_calls") or []:
                names[call["id"]] = call["function"]["name"]
                calls.append({"name": call["function"]["name"], "args": json.loads(call["function"]["arguments"] or "{}")})
            block = f"\n```tool_calls\n{get_json(calls)}\n```" if calls else ""
            chat.append(f"[assistant]\n{text}{block}".rstrip())
        elif role == "tool":
            name = names.get(str(message.get("tool_call_id")), "tool")
            chat.append(f"[tool result: {name}]\n{text}")
    parts = [f"<system>\n{chr(10).join(system)}\n</system>"] if system else []
    if tools and choice != "none":
        parts.append(f"<tools>\n{get_tool_rules(tools, choice)}\n</tools>")
    parts.append(f"<chat>\n{chr(10).join(chat)}\n</chat>")
    parts.append("Write only the next [assistant] message, without the [assistant] tag.")
    return "\n\n".join(parts)


def get_calls(text: str, names: set[str]) -> tuple[str, list[dict[str, Any]]]:
    decoder = json.JSONDecoder()
    for match in reversed(list(re.finditer(r"```(?:tool_calls|json)?[ \t]*\n\s*(?=[\[{])", text))):
        try:
            data, end = decoder.raw_decode(text, match.end())
        except json.JSONDecodeError:
            continue
        close = re.match(r"\s*```", text[end:])
        end += close.end() if close else 0
        items = data if isinstance(data, list) else data.get("tool_calls") or [data]
        calls = [
            {
                "id": f"call_{secrets.token_hex(8)}",
                "type": "function",
                "function": {"name": item["name"], "arguments": get_json(item.get("args") or item.get("arguments") or {})},
            }
            for item in items
            if isinstance(item, dict) and item.get("name") in names
        ]
        if calls:
            return (text[: match.start()] + text[end:]).strip(), calls
    return text, []


def get_reply(text: str, request: dict[str, Any], prompt: str) -> dict[str, Any]:
    names = {tool["function"]["name"] for tool in request.get("tools") or []}
    content, calls = get_calls(text, names) if names else (text, [])
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if calls:
        message["tool_calls"] = calls
    usage = {"prompt_tokens": len(prompt) // 4, "completion_tokens": len(text) // 4}
    usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
    return {"choices": [{"message": message, "finish_reason": "tool_calls" if calls else "stop"}], "usage": usage}
