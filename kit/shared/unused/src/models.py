from dataclasses import dataclass, field
from enum import Enum


class Gateway(Enum):
    UNUSED = ("unused", "unused.market", "config.json", "unused.key", "UNUSED_API_KEY", "unused-", True, "")
    EXP = ("exp", "experientiallabs.ai", "exp.json", "exp.key", "EXPLABS_API_KEY", "exp-", False, "")
    WEB = ("web", "Gemini Web", "web.json", "web/cookies.json", "", "web-", False, "agy")

    def __init__(
        self,
        key: str,
        title: str,
        config: str,
        key_file: str,
        env_key: str,
        prefix: str,
        has_legacy: bool,
        only: str,
    ) -> None:
        self.key: str = key
        self.title: str = title
        self.config: str = config
        self.key_file: str = key_file
        self.env_key: str = env_key
        self.prefix: str = prefix
        self.has_legacy: bool = has_legacy
        self.only: str = only

    @property
    def is_web(self) -> bool:
        return self is Gateway.WEB

    def fits(self, agent: str) -> bool:
        return not self.only or self.only == agent

    @classmethod
    def from_key(cls, key: str) -> "Gateway":
        return next(gateway for gateway in cls if gateway.key == key)

    @classmethod
    def has_key(cls, key: str) -> bool:
        return any(gateway.key == key for gateway in cls)


@dataclass
class Config:
    url: str
    model: str
    smart: str
    context: int
    output: int
    claude_env: dict[str, str]
    models: dict[str, str]
    judge: str = ""
    fallback: list[str] = field(default_factory=list)

    def pick(self, name: str) -> None:
        wanted = (name or self.model).lower()
        self.model = next(
            (model for model, label in self.models.items() if wanted in (model.lower(), label.lower())),
            name or self.model,
        )
        self.models.setdefault(self.model, self.model)


class WebModel(Enum):
    PRO = ("pro", 3, 4)
    THINKING = ("thinking", 2, 0)
    FLASH = ("flash", 1, 4)

    def __init__(self, key: str, mode: int, think: int) -> None:
        self.key: str = key
        self.mode: int = mode
        self.think: int = think

    @classmethod
    def from_key(cls, key: str) -> "WebModel":
        return next((model for model in cls if model.key == key), WebModel.FLASH)

    def get_order(self) -> list["WebModel"]:
        models = list(WebModel)
        return models[models.index(self) :]
