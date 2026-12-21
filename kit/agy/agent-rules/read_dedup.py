import json
import os
import re
import sys
import tempfile
import time
from contextlib import contextmanager
from collections.abc import Iterator
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path.home() / ".agent-setup" / "hooks"))
try:
    import budget
except ImportError:
    budget = None


def get_cache_path(conversation_id: str) -> Path:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", conversation_id)[:64] or "default"
    return Path(tempfile.gettempdir()) / "agent-setup-read-cache" / f"{safe_id}.json"


@contextmanager
def hold_lock(path: Path) -> Iterator[None]:
    lock_path = path.with_suffix(".lock")
    lock_fd: int | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            try:
                lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
                break
            except FileExistsError:
                try:
                    if time.time() - lock_path.stat().st_mtime > 5.0:
                        lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                time.sleep(0.01)
        yield
    finally:
        if lock_fd is not None:
            try:
                os.close(lock_fd)
            except OSError:
                pass
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass


def load_cache(path: Path) -> dict[str, Any]:
    try:
        if path.is_file():
            data: Any = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def save_cache(path: Path, cache: dict[str, Any]) -> None:
    try:
        files = cache.get("files")
        if isinstance(files, dict) and len(files) > 200:
            items = sorted(files.items(), key=lambda pair: int(pair[1].get("last_step") or 0))
            cache["files"] = dict(items[-200:])
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f"{path.stem}.{os.getpid()}.{time.monotonic_ns()}.tmp")
        temp.write_text(json.dumps(cache), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        pass


def to_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def is_secret_path(target: Path) -> bool:
    candidates = [target]
    try:
        candidates.append(target.resolve())
    except OSError:
        pass
    for item in candidates:
        parts = [part.lower() for part in item.parts]
        if item.name.lower() == ".env" or any(part in ("secrets", ".secrets") for part in parts[:-1]):
            return True
    return False


def is_media(target: Path) -> bool:
    return target.suffix.lower() in (
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".bmp",
        ".ico",
        ".svg",
        ".pdf",
        ".mp3",
        ".wav",
        ".ogg",
        ".flac",
        ".mp4",
        ".mov",
        ".webm",
        ".mkv",
        ".avi",
    )


def has_new_checkpoint(transcript: str, cache: dict[str, Any]) -> bool:
    if not transcript:
        return False
    path = Path(transcript)
    try:
        size = path.stat().st_size
    except OSError:
        return False
    seen = int(cache.get("transcript_offset") or 0)
    if seen > size:
        cache["transcript_offset"] = size
        return True
    if seen == size:
        return False
    is_hit = False
    try:
        with path.open("rb") as handle:
            handle.seek(seen)
            chunk = handle.read(size - seen)
            is_hit = b'"CHECKPOINT"' in chunk
    except OSError:
        return False
    cache["transcript_offset"] = size
    return is_hit


def get_read_plan(
    target: Path,
    size: int,
    start: int | None,
    end: int | None,
    offset: int | None,
    is_capped: bool,
    fill: float,
) -> tuple[tuple[int, int, int] | None, dict[str, int] | None, str | None]:
    byte_off = offset if offset is not None else 0
    if byte_off > 0 or is_media(target):
        return (start or 0, end or 0, byte_off), None, None
    if not is_capped and size > 46080:
        return (start or 0, end or 0, 0), None, None
    lo = max(1, start or 1)
    is_bounded = start is not None and end is not None
    req_hi = max(lo, end) if end is not None else lo + 799
    hard_limit = 200 if is_bounded else 80
    byte_limit = 4000 if is_bounded else 3200
    if budget:
        hard_limit = budget.scale(fill, 400, 200) if is_bounded else budget.scale(fill, 120, 80)
        byte_limit = budget.scale(fill, 6000, 4000) if is_bounded else budget.scale(fill, 4000, 3200)
    preview_bytes = byte_limit - 1000 if start is None and end is None else byte_limit
    line_num = 0
    in_bytes = 0
    cap_hi = 0
    full_hi = 0
    has_more = False
    try:
        with target.open("rb") as handle:
            for line_num, raw_line in enumerate(handle, 1):
                if line_num < lo:
                    continue
                if line_num > req_hi:
                    break
                line_len = len(raw_line)
                if line_num == lo and is_capped and line_len > 20000:
                    return None, None, f"Line {lo} is {round(line_len / 1024)} KB (minified or giant line); inspect with Select-String or a short python snippet instead of read_file."
                in_bytes += line_len + (len(str(line_num)) + 2 if is_capped else 0)
                full_hi = line_num
                count = line_num - lo + 1
                if not is_capped:
                    cap_hi = line_num
                    if in_bytes >= 46080:
                        break
                    continue
                if count <= hard_limit and in_bytes <= preview_bytes:
                    cap_hi = line_num
                elif count > hard_limit + 100 or in_bytes > byte_limit + 1200:
                    has_more = True
                    break
    except OSError:
        return None, None, None
    if full_hi == 0:
        return None, None, None
    if not is_capped:
        return (lo, full_hi, 0), None, None
    if not has_more:
        return (lo, full_hi, 0), None, None
    hi = max(lo, cap_hi)
    overwrite: dict[str, int] = {"EndLine": hi}
    if start is None:
        overwrite["StartLine"] = lo
    return (lo, hi, 0), overwrite, None


def get_seen_end(spans: list[list[int]], span: tuple[int, int, int]) -> int:
    lo, hi, offset = span
    if offset:
        return hi if any(item[:3] == list(span) for item in spans) else -1
    end = lo - 1
    for start, stop, byte, _ in sorted(spans):
        if start > end + 1:
            break
        if start > 0 and not byte:
            end = max(end, stop)
    return min(end, hi)


def get_reply(raw: str) -> dict[str, Any]:
    if not raw.strip():
        return {"decision": "ask"}
    try:
        data: Any = json.loads(raw)
    except ValueError:
        return {"decision": "ask"}
    if not isinstance(data, dict):
        return {"decision": "ask"}
    call = data.get("toolCall")
    if not isinstance(call, dict) or call.get("name") != "read_file":
        return {"decision": "ask"}
    args = call.get("args")
    if not isinstance(args, dict):
        return {"decision": "ask"}
    raw_path = args.get("Path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return {"decision": "ask"}
    target = Path(raw_path)
    if is_secret_path(target):
        return {"decision": "deny", "reason": "Blocked reading secret file (.env / secrets); ask the user if needed."}
    if not target.is_file():
        return {"decision": "ask"}
    conversation_id = str(data.get("conversationId") or "")
    step_idx = to_int(data.get("stepIdx"))
    if step_idx is None:
        return {"decision": "ask"}
    try:
        stat = target.stat()
    except OSError:
        return {"decision": "ask"}
    is_capped = os.environ.get("TOKEN_OPTIMIZER_READ_CAP", "").strip() != "0"
    span, overwrite, block_reason = get_read_plan(
        target,
        stat.st_size,
        to_int(args.get("StartLine")),
        to_int(args.get("EndLine")),
        to_int(args.get("ByteOffset")),
        is_capped,
        budget.get_agy_fill(data) if budget and is_capped else 1.0,
    )
    if block_reason:
        return {"decision": "deny", "reason": block_reason}
    if span is None:
        return {"decision": "ask"}
    cache_path = get_cache_path(conversation_id)
    transcript = str(data.get("transcriptPath") or "")
    with hold_lock(cache_path):
        cache = load_cache(cache_path)
        prev_max = int(cache.get("max_step") or 0)
        if cache.get("version") != 3 or prev_max - step_idx > 16:
            cache = {"version": 3, "max_step": step_idx, "transcript_offset": 0, "files": {}}
        cache["max_step"] = max(int(cache.get("max_step") or 0), step_idx)
        files: dict[str, Any] = cache.setdefault("files", {})
        if has_new_checkpoint(transcript, cache):
            for saved in files.values():
                saved["warned"] = ""
        key = str(target.resolve()).lower()
        entry = files.get(key)
        if not isinstance(entry, dict) or entry.get("mtime") != stat.st_mtime_ns or entry.get("size") != stat.st_size:
            entry = {"mtime": stat.st_mtime_ns, "size": stat.st_size, "last_step": step_idx, "spans": [], "warned": ""}
        fresh_spans: list[list[int]] = []
        for item in entry.get("spans") or []:
            if isinstance(item, list) and len(item) == 4 and step_idx - int(item[3]) >= -16:
                fresh_spans.append([int(x) for x in item])
        span_len = span[1] - span[0] + 1 if span[0] > 0 and span[1] >= span[0] else 0
        if span_len >= 40 or span[2] > 0:
            end = get_seen_end(fresh_spans, span)
            tag = f"{span[0]}-{args.get('EndLine') or 0}-{span[2]}"
            seen = end - span[0] + 1
            if end == span[1] or (args.get("EndLine") is None and seen >= 40):
                if entry.get("warned") != tag:
                    entry["warned"] = tag
                    save_cache(cache_path, cache)
                    return {
                        "decision": "deny",
                        "reason": f"Already read lines {span[0]}-{end} of this unchanged file. Use the summary, request just the missing lines with StartLine/EndLine, or retry once if needed.",
                    }
            elif seen >= 40 and is_capped and not span[2]:
                span = (end + 1, span[1], 0)
                overwrite = {"StartLine": span[0], "EndLine": span[1]}
        entry["warned"] = ""
        fresh_spans.append([span[0], span[1], span[2], step_idx])
        entry["spans"] = fresh_spans[-16:]
        entry["last_step"] = step_idx
        files[key] = entry
        save_cache(cache_path, cache)
    if overwrite:
        return {"decision": "ask", "overwrite": overwrite}
    return {"decision": "ask"}


def main() -> int:
    try:
        reply = get_reply(sys.stdin.read())
    except Exception:
        reply = {"decision": "ask"}
    sys.stdout.write(json.dumps(reply))
    return 0


if __name__ == "__main__":
    sys.exit(main())
