import json
import secrets
from collections.abc import Iterable
from typing import Any


def get_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class History:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.blocks: list[dict[str, Any]] = []
        self.waiting: dict[str, str] = {}
        self.count: int = 0

    def add(self, role: str, parts: list[dict[str, Any]]) -> None:
        others = [part for part in parts if "functionResponse" not in part]
        if role == "model":
            self._add_reply(others)
        else:
            self._add_input(others)
        for part in parts:
            if "functionResponse" in part:
                self._add_result(part["functionResponse"])

    def get_messages(self) -> list[dict[str, Any]]:
        self._flush()
        return self.messages

    def _add_reply(self, parts: list[dict[str, Any]]) -> None:
        calls: list[dict[str, Any]] = []
        text = "".join(part.get("text", "") for part in parts)
        if not text and not any("functionCall" in part for part in parts):
            return
        if self.blocks or (self.messages and self.messages[-1]["role"] != "assistant"):
            self._flush()
        for part in parts:
            if "functionCall" not in part:
                continue
            call: dict[str, Any] = part["functionCall"]
            self.count += 1
            key: str = call.get("id") or f"call_{self.count}"
            self.waiting[key] = call["name"]
            function = {"name": call["name"], "arguments": get_json(call.get("args") or {})}
            calls.append({"id": key, "type": "function", "function": function})
        if not self.messages or self.messages[-1]["role"] != "assistant":
            self.messages.append({"role": "assistant", "content": ""})
        self.messages[-1]["content"] += text
        if calls:
            self.messages[-1].setdefault("tool_calls", []).extend(calls)

    def _add_input(self, parts: list[dict[str, Any]]) -> None:
        for part in parts:
            if "text" in part:
                self.blocks.append({"type": "text", "text": part["text"]})
            else:
                file: dict[str, str] = part.get("inlineData") or part.get("fileData") or {}
                kind = file.get("mimeType", "unknown type")
                if kind.startswith("image/") and "data" in file:
                    url = f"data:{kind};base64,{file['data']}"
                    self.blocks.append({"type": "image_url", "image_url": {"url": url}})
                elif file:
                    self.blocks.append({"type": "text", "text": f"[file not sent: {kind}]"})

    def _add_result(self, reply: dict[str, Any]) -> None:
        key: str = reply.get("id", "")
        if key not in self.waiting:
            key = next((call for call, name in self.waiting.items() if name == reply.get("name")), "")
        content = get_json(reply.get("response") or {})
        if not key:
            self.blocks.append({"type": "text", "text": f"{reply.get('name')} result: {content}"})
            return
        del self.waiting[key]
        self.messages.append({"role": "tool", "tool_call_id": key, "content": content})

    def _flush(self) -> None:
        for key in self.waiting:
            self.messages.append({"role": "tool", "tool_call_id": key, "content": "no result"})
        self.waiting = {}
        if not self.blocks:
            return
        if all(block["type"] == "text" for block in self.blocks):
            self.messages.append({"role": "user", "content": "\n".join(block["text"] for block in self.blocks)})
        else:
            self.messages.append({"role": "user", "content": self.blocks})
        self.blocks = []


def get_schema(value: Any) -> Any:
    if isinstance(value, list):
        return [get_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {
        key: item.lower() if key == "type" and isinstance(item, str) else get_schema(item)
        for key, item in value.items()
    }


def get_tools(body: dict[str, Any]) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    for group in body.get("tools") or []:
        for item in group.get("functionDeclarations") or []:
            schema = item.get("parametersJsonSchema") or get_schema(item.get("parameters"))
            function = {
                "name": item["name"],
                "description": item.get("description", ""),
                "parameters": schema or {"type": "object", "properties": {}},
            }
            tools.append({"type": "function", "function": function})
    return sorted(tools, key=lambda tool: tool["function"]["name"])


def to_chat(model: str, body: dict[str, Any], is_stream: bool, limit: int) -> dict[str, Any]:
    history = History()
    system = "\n".join(part.get("text", "") for part in (body.get("systemInstruction") or {}).get("parts", []))
    if system:
        history.messages.append({"role": "system", "content": system})
    for content in body.get("contents") or []:
        parts = [part for part in content.get("parts") or [] if not part.get("thought")]
        history.add(content.get("role", "user"), parts)
    settings: dict[str, Any] = body.get("generationConfig") or {}
    request: dict[str, Any] = {
        "model": model,
        "messages": history.get_messages(),
        "max_tokens": settings.get("maxOutputTokens") or limit,
        "stream": is_stream,
    }
    if is_stream:
        request["stream_options"] = {"include_usage": True}
    tools = get_tools(body)
    if tools:
        request["tools"] = tools
        mode = ((body.get("toolConfig") or {}).get("functionCallingConfig") or {}).get("mode")
        if mode in ("ANY", "NONE"):
            request["tool_choice"] = "required" if mode == "ANY" else "none"
    if "stopSequences" in settings:
        request["stop"] = settings["stopSequences"]
    if settings.get("responseMimeType") == "application/json":
        request["response_format"] = {"type": "json_object"}
    level = str((settings.get("thinkingConfig") or {}).get("thinkingLevel", "")).lower()
    efforts = {"minimal": "low", "low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}
    if level in efforts:
        request["reasoning_effort"] = efforts[level]
    return request


def get_calls(calls: Iterable[dict[str, str]], reason: str) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = []
    for call in calls:
        try:
            arguments: dict[str, Any] = json.loads(call["arguments"] or "{}")
        except json.JSONDecodeError:
            if reason == "length":
                continue
            arguments = {}
        key = call["id"] or f"call_{secrets.token_hex(8)}"
        parts.append({"functionCall": {"id": key, "name": call["name"], "args": arguments}})
    return parts


def get_chunk(parts: list[dict[str, Any]], reason: str = "", usage: dict[str, Any] | None = None) -> dict[str, Any]:
    candidate: dict[str, Any] = {"content": {"role": "model", "parts": parts}, "index": 0}
    if reason:
        candidate["finishReason"] = "MAX_TOKENS" if reason == "length" else "STOP"
    chunk: dict[str, Any] = {"candidates": [candidate]}
    if usage:
        prompt = int(usage.get("prompt_tokens") or 0)
        out = int(usage.get("completion_tokens") or 0)
        total = int(usage.get("total_tokens") or prompt + out)
        if usage.get("prompt_tokens") is None and usage.get("completion_tokens") is not None:
            prompt = max(0, total - out)
        if usage.get("completion_tokens") is None and usage.get("prompt_tokens") is not None:
            out = max(0, total - prompt)
        details = usage.get("prompt_tokens_details") or {}
        cached = details.get("cached_tokens") if isinstance(details, dict) else None
        if cached is None:
            cached = usage.get("prompt_cache_hit_tokens")
        output = usage.get("completion_tokens_details")
        thinking = int(output.get("reasoning_tokens") or 0) if isinstance(output, dict) else 0
        chunk["usageMetadata"] = {
            "promptTokenCount": prompt,
            "candidatesTokenCount": out,
            "totalTokenCount": total,
        }
        if 0 < thinking <= out:
            chunk["usageMetadata"]["thoughtsTokenCount"] = thinking
            chunk["usageMetadata"]["candidatesTokenCount"] = out - thinking
        if cached is not None:
            chunk["usageMetadata"]["cachedContentTokenCount"] = min(prompt, max(0, int(cached)))
    return chunk


class Stream:
    def __init__(self) -> None:
        self.calls: dict[int, dict[str, str]] = {}
        self.reason: str = ""
        self.usage: dict[str, Any] = {}

    def add(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        if data.get("error"):
            raise ValueError(json.dumps(data["error"]))
        for key, value in (data.get("usage") or {}).items():
            if isinstance(value, dict):
                self.usage.setdefault(key, {}).update(value)
            elif value is not None:
                self.usage[key] = value
        chunks: list[dict[str, Any]] = []
        for choice in (data.get("choices") or [])[:1]:
            delta: dict[str, Any] = choice.get("delta") or {}
            thought = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(thought, str) and thought:
                chunks.append(get_chunk([{"text": thought, "thought": True}]))
            if delta.get("content"):
                chunks.append(get_chunk([{"text": delta["content"]}]))
            for piece in delta.get("tool_calls") or []:
                call = self.calls.setdefault(piece.get("index", 0), {"id": "", "name": "", "arguments": ""})
                function: dict[str, str] = piece.get("function") or {}
                call["id"] = piece.get("id") or call["id"]
                call["name"] = function.get("name") or call["name"]
                call["arguments"] += function.get("arguments") or ""
            self.reason = choice.get("finish_reason") or self.reason
        return chunks

    def get_last(self) -> dict[str, Any]:
        if not self.reason:
            raise ValueError("reply was cut off")
        parts = get_calls(self.calls.values(), self.reason) or [{"text": ""}]
        return get_chunk(parts, self.reason, self.usage)


def to_gemini(data: dict[str, Any]) -> dict[str, Any]:
    choice: dict[str, Any] = data["choices"][0]
    message: dict[str, Any] = choice.get("message") or {}
    reason: str = choice.get("finish_reason") or "stop"
    calls = [
        {
            "id": call.get("id", ""),
            "name": call["function"]["name"],
            "arguments": call["function"].get("arguments", ""),
        }
        for call in message.get("tool_calls") or []
    ]
    parts: list[dict[str, Any]] = [{"text": message["content"]}] if message.get("content") else []
    parts.extend(get_calls(calls, reason))
    return get_chunk(parts or [{"text": ""}], reason, data.get("usage"))
