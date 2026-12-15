from datetime import datetime
from pathlib import Path


class Backup:
    def __init__(self, home: Path) -> None:
        self.home: Path = home
        self.folder: Path = home / ".agent-setup" / "backups" / f"{datetime.now():%Y%m%d-%H%M%S}"

    def save(self, path: Path) -> None:
        if path.is_file():
            self.store(path, path.read_bytes())

    def store(self, path: Path, data: bytes) -> None:
        copy = self.folder / path.relative_to(self.home)
        if not data or copy.exists():
            return
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(data)
