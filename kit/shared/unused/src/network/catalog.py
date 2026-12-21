import json
import os
import re
import time
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path
from typing import Any


def _load_text(path: Path) -> str:
    if not path.is_file():
        return ""
    try:
        return path.read_bytes().decode("utf-8-sig")
    except OSError:
        return ""


def _load_json(path: Path) -> dict[str, Any]:
    text = _load_text(path)
    if not text.strip():
        return {}
    try:
        data: Any = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _save_json(path: Path, data: dict[str, Any]) -> None:
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f"{target.name}.tmp")
    temp.write_bytes(f"{json.dumps(data, indent=2, ensure_ascii=False)}\n".encode("utf-8"))
    os.replace(temp, target)


def find_key(home: Path, key_file: str, env_key: str, has_legacy: bool, url: str) -> tuple[str, str]:
    if env_key:
        env_value = os.environ.get(env_key, "").strip()
        if env_value:
            return env_value, "env"
    if key_file:
        saved = _load_text(home / ".agent-setup" / key_file).strip()
        if saved:
            return saved, "saved"
    if has_legacy:
        old = _load_json(home / ".claude" / "settings_unused.json").get("env", {})
        if isinstance(old, dict):
            base = str(old.get("ANTHROPIC_BASE_URL", "")).rstrip("/")
            token = str(old.get("ANTHROPIC_AUTH_TOKEN", "")).strip()
            if base == url.rstrip("/") and token:
                return token, "legacy"
    return "", ""


def fetch_models(url: str, key: str, gateway_key: str, timeout: float = 8) -> Any:
    base = url.rstrip("/")
    endpoint = f"{base}/models" if base.endswith("/v1") else f"{base}/v1/models"
    headers = {"Accept": "application/json", "User-Agent": f"{gateway_key}-bridge"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(endpoint, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        return json.load(reply)


def _get_positive_int(entry: dict[str, Any], keys: tuple[str, ...]) -> int:
    sources: list[dict[str, Any]] = [entry]
    for nested in ("limits", "top_provider"):
        part = entry.get(nested)
        if isinstance(part, dict):
            sources.append(part)
    for source in sources:
        for key in keys:
            value = source.get(key)
            if isinstance(value, bool):
                continue
            if isinstance(value, int) and value > 0:
                return value
            if isinstance(value, str) and value.isdigit() and int(value) > 0:
                return int(value)
    return 0


def _is_chat_model(model_id: str, entry: dict[str, Any]) -> bool:
    bad_kinds = (
        "embedding",
        "embeddings",
        "image",
        "image_generation",
        "audio",
        "audio_speech",
        "audio_transcription",
        "tts",
        "transcription",
        "rerank",
        "moderation",
        "video",
    )
    for field in ("type", "mode"):
        if str(entry.get(field) or "").strip().lower() in bad_kinds:
            return False
    pattern = (
        r"(?:^|[-_/:.])"
        r"(embed(?:ding)?s?|rerank(?:er)?|whisper|tts|speech|transcribe|"
        r"dall-e|imagen|midjourney|flux|stable-diffusion|moderation|"
        r"omni-moderation|babbage|davinci|realtime|audio-preview|sora|veo)"
        r"(?:$|[-_/:.])"
    )
    return not re.search(pattern, model_id.lower())


def _format_label(model_id: str, raw_label: str) -> str:
    if raw_label and raw_label.lower() != model_id.lower():
        return raw_label
    clean = model_id.rsplit("/", 1)[-1]
    clean = re.sub(r"(?<=[a-zA-Z]-)(\d{1,2})-(\d{1,2})(?=$|-)", r"\1.\2", clean)
    parts = [part for part in re.split(r"[-_]+", clean) if part]
    if len(parts) >= 3 and parts[-1].lower() == "model":
        parts = parts[:-1]
    known = {
        "glm": "GLM",
        "gpt": "GPT",
        "deepseek": "DeepSeek",
        "minimax": "MiniMax",
        "oai": "OAI",
        "ai": "AI",
        "oss": "OSS",
        "vl": "VL",
        "xl": "XL",
        "xxl": "XXL",
        "moe": "MoE",
        "r1": "R1",
    }
    words: list[str] = []
    for part in parts:
        low = part.lower()
        if low in known:
            words.append(known[low])
        elif re.fullmatch(r"[a-zA-Z]\d+(?:\.\d+)?", part):
            words.append(part.upper())
        elif re.fullmatch(r"[a-zA-Z]?\d+[bBmMkK]", part):
            words.append(part.upper())
        elif re.fullmatch(r"\d+(?:\.\d+)*", part):
            words.append(part)
        else:
            words.append(f"{part[:1].upper()}{part[1:]}")
    return " ".join(words) or model_id


def _make_unique_labels(raw: list[tuple[str, str]]) -> dict[str, str]:
    counts: dict[str, int] = {}
    for _, label in raw:
        key = label.lower()
        counts[key] = counts.get(key, 0) + 1
    models: dict[str, str] = {}
    used: set[str] = set()
    for model_id, label in raw:
        final = f"{label} ({model_id})" if counts[label.lower()] > 1 else label
        if final.lower() in used:
            final = model_id
        used.add(final.lower())
        models[model_id] = final
    return models


def parse_models(payload: Any) -> tuple[dict[str, str], dict[str, int], dict[str, int]]:
    items: list[Any]
    if isinstance(payload, dict):
        raw_items = payload.get("data")
        if not isinstance(raw_items, list):
            raw_items = payload.get("models")
        items = raw_items if isinstance(raw_items, list) else []
    elif isinstance(payload, list):
        items = payload
    else:
        items = []
    seen: set[str] = set()
    all_rows: list[tuple[str, str, dict[str, Any]]] = []
    for item in items:
        entry: dict[str, Any]
        if isinstance(item, str):
            model_id = item.strip().removeprefix("models/")
            raw_label = ""
            entry = {}
        elif isinstance(item, dict):
            model_id = str(item.get("id") or item.get("name") or "").strip().removeprefix("models/")
            raw_label = str(item.get("display_name") or item.get("displayName") or item.get("label") or "").strip()
            entry = item
        else:
            continue
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        all_rows.append((model_id, _format_label(model_id, raw_label), entry))
    chat_rows = [row for row in all_rows if _is_chat_model(row[0], row[2])]
    picked = chat_rows or all_rows
    models = _make_unique_labels([(model_id, label) for model_id, label, _ in picked])
    context_keys = (
        "context_length",
        "context_window",
        "max_context_length",
        "max_context_window",
        "input_token_limit",
        "inputTokenLimit",
        "max_input_tokens",
        "max_prompt_tokens",
        "context",
    )
    output_keys = ("max_output_tokens", "output_token_limit", "outputTokenLimit", "max_completion_tokens", "output")
    contexts: dict[str, int] = {}
    outputs: dict[str, int] = {}
    for model_id, _, entry in picked:
        context = _get_positive_int(entry, context_keys)
        if context:
            contexts[model_id] = context
        output = _get_positive_int(entry, output_keys)
        if output:
            outputs[model_id] = output
    return models, contexts, outputs


def _get_tokens(model_id: str) -> list[str]:
    clean = model_id.rsplit("/", 1)[-1].lower()
    return [token for token in re.split(r"[-_/]+", clean) if token]


def _get_words(model_id: str) -> set[str]:
    clean = model_id.rsplit("/", 1)[-1].lower()
    return {word for word in re.split(r"[^a-z0-9]+", clean) if word}


def _has_family(model_id: str, name: str) -> bool:
    tokens = _get_tokens(model_id)
    if not tokens:
        return False
    first = tokens[0]
    if first == name:
        return True
    return first.startswith(name) and len(first) > len(name) and first[len(name)].isdigit()


def _get_version(model_id: str) -> tuple[tuple[int, ...], int]:
    numbers: list[int] = []
    date = 0
    for token in _get_tokens(model_id):
        if re.fullmatch(r"20\d{6}", token):
            date = max(date, int(token))
            continue
        if numbers and re.fullmatch(r"(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])", token):
            date = max(date, int(token))
            continue
        if re.fullmatch(r"[a-z]?\d+(?:\.\d+)?[bmk]", token):
            continue
        for match in re.findall(r"\d+", token):
            value = int(match)
            if value < 10000:
                numbers.append(value)
    while len(numbers) > 1 and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers), date


def _is_stable(words: set[str]) -> int:
    unstable = ("preview", "beta", "alpha", "exp", "experimental", "rc", "nightly", "canary")
    return 0 if any(tag in words for tag in unstable) else 1


def _pick_best(
    ids: list[str],
    tiers: list[tuple[Any, Any]],
) -> str:
    for match, bonus in tiers:
        found: list[tuple[tuple[int, ...], int, int, int, int, str]] = []
        for index, model_id in enumerate(ids):
            if not match(model_id):
                continue
            version, date = _get_version(model_id)
            words = _get_words(model_id)
            found.append((version, bonus(model_id), _is_stable(words), date, -index, model_id))
        if found:
            found.sort()
            return found[-1][5]
    return ids[0]


def pick_defaults(models: dict[str, str]) -> tuple[str, str, str]:
    ids = list(models)
    if not ids:
        return "", "", ""
    cheap_tags = ("flash", "lite", "mini", "nano", "small", "air", "haiku", "luna", "fast", "micro", "spark")
    smart_tags = ("pro", "thinking", "reasoner", "reasoning", "max", "ultra", "opus", "astra", "argon", "large", "r1")

    def is_cheap(model_id: str) -> bool:
        words = _get_words(model_id)
        return any(tag in words for tag in cheap_tags)

    def is_smart(model_id: str) -> bool:
        words = _get_words(model_id)
        return any(tag in words for tag in smart_tags)

    def plain_bonus(model_id: str) -> int:
        return 0 if is_smart(model_id) else 1

    def kimi_bonus(model_id: str) -> int:
        words = _get_words(model_id)
        if any(tag in words for tag in ("pro", "thinking", "reasoner", "max")):
            return 2
        return 0 if "code" in words else 1

    everyday = _pick_best(
        ids,
        [
            (lambda item: _has_family(item, "glm") and not is_cheap(item), plain_bonus),
            (lambda item: _has_family(item, "deepseek") and not is_cheap(item) and not is_smart(item), plain_bonus),
            (lambda item: _has_family(item, "deepseek") and not is_cheap(item), plain_bonus),
            (lambda item: _has_family(item, "qwen") and not is_cheap(item), plain_bonus),
            (lambda item: _has_family(item, "claude") and "sonnet" in _get_words(item), plain_bonus),
            (lambda item: _has_family(item, "minimax") and not is_cheap(item), plain_bonus),
            (lambda item: _has_family(item, "gpt") and not is_cheap(item) and not is_smart(item), plain_bonus),
            (lambda item: _has_family(item, "experiential") and "medium" in _get_words(item), plain_bonus),
            (lambda item: not is_cheap(item), plain_bonus),
        ],
    )
    smart = _pick_best(
        ids,
        [
            (lambda item: _has_family(item, "kimi") and not is_cheap(item), kimi_bonus),
            (lambda item: _has_family(item, "deepseek") and is_smart(item), lambda _: 1),
            (lambda item: _has_family(item, "claude") and "opus" in _get_words(item), lambda _: 1),
            (lambda item: _has_family(item, "gpt") and is_smart(item), lambda _: 1),
            (lambda item: _has_family(item, "gemini") and is_smart(item), lambda _: 1),
            (lambda item: _has_family(item, "experiential") and "large" in _get_words(item), lambda _: 1),
            (lambda item: is_smart(item), lambda _: 1),
            (lambda item: item == everyday, lambda _: 1),
        ],
    )
    judge = _pick_best(
        ids,
        [
            (lambda item: _has_family(item, "deepseek") and is_cheap(item), lambda _: 1),
            (lambda item: _has_family(item, "glm") and is_cheap(item), lambda _: 1),
            (lambda item: _has_family(item, "gemini") and is_cheap(item), lambda _: 1),
            (lambda item: _has_family(item, "claude") and "haiku" in _get_words(item), lambda _: 1),
            (lambda item: _has_family(item, "gpt") and is_cheap(item), lambda _: 1),
            (lambda item: _has_family(item, "experiential") and "small" in _get_words(item), lambda _: 1),
            (lambda item: is_cheap(item), lambda _: 1),
            (lambda item: item == everyday, lambda _: 1),
        ],
    )
    return everyday, smart, judge


def get_cache_path(home: Path, gateway_key: str) -> Path:
    return home / ".agent-setup" / "run" / f"{gateway_key}-models.json"


def get_prefs_path(home: Path, gateway_key: str) -> Path:
    return home / ".agent-setup" / "switch" / f"{gateway_key}-prefs.json"


def load_cache(home: Path, gateway_key: str, url: str) -> dict[str, Any]:
    data = _load_json(get_cache_path(home, gateway_key))
    if str(data.get("url") or "").rstrip("/") != url.rstrip("/"):
        return {}
    raw_models = data.get("models")
    if not isinstance(raw_models, dict) or not raw_models:
        return {}
    models = {str(key): str(value) for key, value in raw_models.items() if str(key)}
    if not models:
        return {}
    raw_contexts = data.get("contexts")
    raw_outputs = data.get("outputs")
    contexts = (
        {str(key): int(value) for key, value in raw_contexts.items() if isinstance(value, int) and value > 0}
        if isinstance(raw_contexts, dict)
        else {}
    )
    outputs = (
        {str(key): int(value) for key, value in raw_outputs.items() if isinstance(value, int) and value > 0}
        if isinstance(raw_outputs, dict)
        else {}
    )
    fetched = data.get("fetched_at")
    fetched_at = float(fetched) if isinstance(fetched, (int, float)) else 0.0
    return {"url": url.rstrip("/"), "fetched_at": fetched_at, "models": models, "contexts": contexts, "outputs": outputs}


def save_cache(
    home: Path,
    gateway_key: str,
    url: str,
    models: dict[str, str],
    contexts: dict[str, int],
    outputs: dict[str, int],
) -> None:
    data: dict[str, Any] = {
        "url": url.rstrip("/"),
        "fetched_at": time.time(),
        "models": models,
        "contexts": contexts,
        "outputs": outputs,
    }
    _save_json(get_cache_path(home, gateway_key), data)


def load_prefs(home: Path, gateway_key: str) -> dict[str, Any]:
    return _load_json(get_prefs_path(home, gateway_key))


def save_prefs(home: Path, gateway_key: str, prefs: dict[str, Any]) -> None:
    path = get_prefs_path(home, gateway_key)
    clean = {key: value for key, value in prefs.items() if value}
    if not clean:
        path.unlink(missing_ok=True)
        return
    _save_json(path, clean)


def load_gateway_config(
    home: Path,
    gateway_key: str,
    url: str,
    key: str,
    default_context: int = 200000,
    default_output: int = 16384,
    max_age: float = 0,
    timeout: float = 8,
    allow_empty: bool = False,
    cache_only: bool = False,
    should_cache: bool = True,
) -> dict[str, Any]:
    clean_url = url.rstrip("/")
    cache = load_cache(home, gateway_key, clean_url)
    models: dict[str, str] = {}
    contexts: dict[str, int] = {}
    outputs: dict[str, int] = {}
    error_text = ""
    use_cache = cache_only or (
        max_age > 0 and bool(cache) and (time.time() - float(cache["fetched_at"])) < max_age
    )
    if use_cache:
        models = dict(cache.get("models", {}))
        contexts = dict(cache.get("contexts", {}))
        outputs = dict(cache.get("outputs", {}))
    elif key:
        try:
            payload = fetch_models(clean_url, key, gateway_key, timeout)
            models, contexts, outputs = parse_models(payload)
            if models:
                if should_cache:
                    try:
                        save_cache(home, gateway_key, clean_url, models, contexts, outputs)
                    except OSError:
                        pass
            else:
                error_text = f"{gateway_key} returned no models"
        except (urllib.error.URLError, HTTPException, OSError, ValueError, TypeError) as error:
            error_text = str(error)
        if not models and cache:
            models = dict(cache["models"])
            contexts = dict(cache["contexts"])
            outputs = dict(cache["outputs"])
    elif cache:
        models = dict(cache["models"])
        contexts = dict(cache["contexts"])
        outputs = dict(cache["outputs"])
    else:
        error_text = f"no {gateway_key} api key"
    if not models and not allow_empty:
        raise ValueError(f"could not load {gateway_key} models: {error_text or 'empty list'}")
    default_model, default_smart, default_judge = pick_defaults(models)
    prefs = load_prefs(home, gateway_key)
    model = str(prefs.get("model") or "")
    if model not in models:
        model = default_model
    smart = str(prefs.get("smart") or "")
    if smart not in models:
        smart = default_smart
    judge = str(prefs.get("judge") or "")
    if judge not in models:
        judge = default_judge
    raw_env = prefs.get("claude_env")
    claude_env = (
        {str(name): str(value) for name, value in raw_env.items()} if isinstance(raw_env, dict) else {}
    )
    ordered: dict[str, str] = {}
    for top in (model, smart):
        if top and top in models and top not in ordered:
            ordered[top] = models[top]
    for model_id, label in models.items():
        if model_id not in ordered:
            ordered[model_id] = label
    return {
        "url": clean_url,
        "model": model,
        "smart": smart,
        "judge": judge,
        "context": default_context,
        "output": default_output,
        "claude_env": claude_env,
        "models": ordered,
        "contexts": contexts,
        "outputs": outputs,
        "defaults": {"model": default_model, "smart": default_smart, "judge": default_judge},
    }
