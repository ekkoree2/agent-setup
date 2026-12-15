import re

from src.exceptions import SetupError


class Toml:
    def __init__(self, text: str) -> None:
        self.lines: list[str] = text.splitlines()

    def get_text(self) -> str:
        return "\n".join(self.lines) + "\n"

    def get(self, table: str, key: str) -> str | None:
        index = self._find(table, key)
        if index is None:
            return None
        return self.lines[index].split("=", 1)[1].strip()

    def set(self, table: str, key: str, value: str) -> None:
        index = self._find(table, key)
        if index is not None:
            old = self.get(table, key) or ""
            if old.count("[") != old.count("]") or old.count("{") != old.count("}"):
                raise SetupError(f"{key} spans many lines, edit it by hand")
            self.lines[index] = f"{key} = {value}"
            return
        area = self._get_area(table)
        if area is None:
            if any(re.match(rf"\s*{re.escape(table)}\s*[.=]", line) for line in self.lines):
                raise SetupError(f"{table} is written inline, edit it by hand")
            self.lines.extend(["", f"[{table}]", f"{key} = {value}"])
            return
        start, end = area
        while end > start and not self.lines[end - 1].strip():
            end -= 1
        self.lines.insert(end, f"{key} = {value}")

    def has_table(self, table: str) -> bool:
        return self._get_area(table) is not None

    def drop(self, table: str, key: str) -> None:
        index = self._find(table, key)
        if index is not None:
            del self.lines[index]

    def drop_empty(self, table: str) -> None:
        area = self._get_area(table)
        if area is None or any(self.lines[index].strip() for index in range(*area)):
            return
        start, end = area[0] - 1, area[1]
        while start and not self.lines[start - 1].strip():
            start -= 1
        self.lines[start:end] = [""] if start and end < len(self.lines) else []

    def _find(self, table: str, key: str) -> int | None:
        area = self._get_area(table)
        if area is None:
            return None
        for index in range(*area):
            if re.match(rf"\s*{re.escape(key)}\s*=", self.lines[index]):
                return index
        return None

    def _get_area(self, table: str) -> tuple[int, int] | None:
        headers = [index for index, line in enumerate(self.lines) if re.match(r"\[.+\]\s*(#.*)?$", line)]
        if not table:
            return 0, headers[0] if headers else len(self.lines)
        for position, index in enumerate(headers):
            if re.match(rf"\[{re.escape(table)}\]\s*(#.*)?$", self.lines[index]):
                end = headers[position + 1] if position + 1 < len(headers) else len(self.lines)
                return index + 1, end
        return None
