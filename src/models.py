import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from src.storage.backup import Backup
from src.utils import load_json


class Mode(Enum):
    SETUP = "setup"
    APPLY = "apply"
    PREVIEW = "preview"
    SAVE = "save"
    SWITCH = "switch"
    USAGE = "usage"


class Agent(Enum):
    CLAUDE = ("claude", "Claude Code", "optimizer + fresh-start")
    CODEX = ("codex", "Codex CLI", "optimizer + explorer/advisor")
    AGY = ("agy", "Antigravity CLI", "optimizer + model routing")

    def __init__(self, key: str, title: str, detail: str) -> None:
        self.key: str = key
        self.title: str = title
        self.detail: str = detail


class Api(Enum):
    OWN = ("own", "your own login", "", "", "", "", "", "", "", 0, 0)
    UNUSED = (
        "unused",
        "unused.market",
        "https://unused.market",
        "UNUSED_BASE_URL",
        "",
        "unused.key",
        "UNUSED_API_KEY",
        "unused-",
        "",
        200000,
        16384,
    )
    EXP = (
        "exp",
        "experientiallabs.ai",
        "https://api.experientiallabs.ai",
        "EXPLABS_BASE_URL",
        "",
        "exp.key",
        "EXPLABS_API_KEY",
        "exp-",
        "",
        200000,
        16384,
    )
    WEB = (
        "web",
        "Gemini Web",
        "https://gemini.google.com",
        "",
        "web.json",
        "web/cookies.json",
        "",
        "web-",
        "agy",
        128000,
        65536,
    )

    def __init__(
        self,
        key: str,
        title: str,
        url: str,
        url_env: str,
        config: str,
        key_file: str,
        env_key: str,
        prefix: str,
        only: str,
        context: int,
        output: int,
    ) -> None:
        self.key: str = key
        self.title: str = title
        self.url: str = url
        self.url_env: str = url_env
        self.config: str = config
        self.key_file: str = key_file
        self.env_key: str = env_key
        self.prefix: str = prefix
        self.only: str = only
        self.context: int = context
        self.output: int = output

    @property
    def is_gateway(self) -> bool:
        return self is not Api.OWN

    def get_url(self) -> str:
        raw = os.environ.get(self.url_env, "").strip() if self.url_env else ""
        base = (raw or self.url).rstrip("/")
        return base[:-3] if base.endswith("/v1") else base

    def fits(self, agent: "Agent") -> bool:
        return not self.only or self.only == agent.key

    @classmethod
    def get_gateways(cls) -> tuple["Api", ...]:
        return tuple(api for api in cls if api.is_gateway and api.env_key)

    @classmethod
    def get_remotes(cls) -> tuple["Api", ...]:
        return tuple(api for api in cls if api.is_gateway)

    @classmethod
    def from_key(cls, key: str) -> "Api":
        return next(api for api in cls if api.key == key)


class Effort(Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"

    @property
    def agy_model(self) -> str:
        labels = {
            Effort.LOW: "Low",
            Effort.MEDIUM: "Medium",
            Effort.HIGH: "High",
            Effort.XHIGH: "XHigh",
        }
        return f"Gemini 4 Neon ({labels[self]})"

    @classmethod
    def from_agy(cls, model: str) -> "Effort | None":
        return next((effort for effort in cls if effort.agy_model == model), None)


class Family(Enum):
    SONNET = ("sonnet", "claude-sonnet-5-5", "e")
    OPUS = ("opus", "claude-opus-5-5", "o")

    def __init__(self, key: str, model: str, button: str) -> None:
        self.key: str = key
        self.model: str = model
        self.button: str = button


class Pair(Enum):
    SONNET = ("sonnet", "sonnet + opus advisor agent", "sonnet", "", (Family.SONNET, Family.OPUS))
    SONNET_OPUS = ("sonnet-opus", "sonnet + built-in opus advisor", "sonnet", "opus", (Family.SONNET,))
    OPUS = ("opus", "opus only", "opus", "", (Family.OPUS,))

    def __init__(self, key: str, title: str, model: str, advisor: str, families: tuple[Family, ...]) -> None:
        self.key: str = key
        self.title: str = title
        self.model: str = model
        self.advisor: str = advisor
        self.families: tuple[Family, ...] = families


@dataclass
class Pick:
    pair: Pair | None = None
    efforts: dict[Family, Effort] = field(default_factory=dict)
    codex_effort: Effort | None = None
    agy_effort: Effort | None = None
    gateway_models: dict[Api, str] = field(default_factory=dict)
    gateway_smarts: dict[Api, str] = field(default_factory=dict)

    def to_settings(self) -> dict[str, Any]:
        settings: dict[str, Any] = {}
        if self.pair:
            settings["model"] = self.pair.model
            settings["advisorModel"] = self.pair.advisor
        if self.efforts:
            settings["modelSettings"] = {
                family.model: {"effortLevel": effort.value} for family, effort in self.efforts.items()
            }
        return settings

    def has_gateway(self, api: Api | None = None) -> bool:
        if api is None:
            return bool(self.gateway_models or self.gateway_smarts)
        return api in self.gateway_models or api in self.gateway_smarts

    def has_any(self) -> bool:
        return bool(self.to_settings() or self.codex_effort or self.agy_effort or self.has_gateway())


class Status(Enum):
    OK = ("ok", "✓", "90")
    ADD = ("added", "+", "92")
    SET = ("updated", "~", "93")
    KEPT = ("kept", "◦", "96")
    SKIP = ("skipped", "·", "90")
    TODO = ("todo", "!", "95")
    FAIL = ("failed", "×", "91")

    def __init__(self, label: str, glyph: str, color: str) -> None:
        self.label: str = label
        self.glyph: str = glyph
        self.color: str = color


@dataclass
class Result:
    status: Status
    text: str


@dataclass
class UsageSnapshot:
    agent: Agent
    model: str = ""
    active_at: float = 0.0
    context_used: int = 0
    context_max: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    last_in: int = 0
    last_out: int = 0
    calls: int = 0
    limits: list[tuple[str, float, int]] = field(default_factory=list)
    credits: float = 0.0
    note: str = ""
    tool_chars: dict[str, int] = field(default_factory=dict)
    cache_writes: int = 0


@dataclass
class State:
    home: Path
    kit_dir: Path
    live: dict[str, Any]
    kit: dict[str, Any]
    apis: dict[Agent, Api]
    installed: dict[Agent, bool]
    codex: tuple[str, str]
    agy: tuple[str, str]
    gateways: dict[Api, dict[str, Any]]
    key_states: dict[Api, str]
    has_setup: bool


@dataclass
class Context:
    home: Path
    kit: Path
    backup: Backup
    agents: tuple[Agent, ...]
    is_preview: bool
    is_forced: bool
    pick: Pick = field(default_factory=Pick)
    apis: dict[Agent, Api] = field(default_factory=dict)
    keys: dict[Api, bool] = field(default_factory=dict)

    @property
    def state(self) -> Path:
        return self.home / ".agent-setup"

    @property
    def claude(self) -> Path:
        return self.home / ".claude"

    @property
    def settings(self) -> Path:
        return self.claude / "settings.json"

    @property
    def wanted(self) -> Path:
        return self.kit / "settings.json"

    def has(self, agent: Agent) -> bool:
        return agent in self.agents

    def load_wanted(self) -> dict[str, Any]:
        return load_json(self.wanted)
