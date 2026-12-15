from abc import ABC, abstractmethod
from collections.abc import Iterator
from pathlib import Path

from src.models import Context, Result, Status
from src.utils import drop_codex_note, get_hash, load_json, load_text, save_json


class Step(ABC):
    title: str = ""

    def __init__(self, context: Context) -> None:
        self.context: Context = context

    @abstractmethod
    def apply(self) -> Iterator[Result]:
        raise NotImplementedError

    def save(self) -> Iterator[Result]:
        yield from ()

    def drop_rules(self, path: Path) -> Result:
        rules = self.context.claude / "CLAUDE.md"
        name = path.relative_to(self.context.home).as_posix()
        record = self.context.state / "copies.json"
        copies = load_json(record)
        if not path.exists() and not path.is_symlink():
            return Result(Status.OK, f"no {name}, a hook adds your Claude rules")
        is_link = path.is_symlink() and path.resolve() == rules.resolve()
        is_copy = path.is_file() and not path.is_symlink() and (
            copies.get(name) == get_hash(path) or drop_codex_note(load_text(path)) == drop_codex_note(load_text(rules))
        )
        if not is_link and not is_copy:
            return Result(Status.KEPT, f"{name} is your own, left as is")
        if self.context.is_preview:
            return Result(Status.SET, f"{name} would be removed, a hook adds your Claude rules")
        self.context.backup.save(path)
        path.unlink()
        if name in copies:
            save_json(record, {key: value for key, value in copies.items() if key != name})
        return Result(Status.SET, f"{name} removed, a hook adds your Claude rules")
