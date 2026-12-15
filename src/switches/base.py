from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from src.models import Agent, Api, Context
from src.utils import load_json, peek_json


class Switch(ABC):
    agent: Agent
    command: str = ""

    def __init__(self, context: Context) -> None:
        self.context: Context = context

    @property
    def tool(self) -> Path:
        return self.context.state / "unused" / "main.py"

    @property
    def record(self) -> Path:
        return self.context.state / "switch" / f"{self.agent.key}.json"

    def get_api(self) -> Api:
        if not self.record.is_file():
            return Api.OWN
        key = str(peek_json(self.record).get("api") or Api.UNUSED.key)
        return next((api for api in Api.get_remotes() if api.key == key), Api.UNUSED)

    def is_on(self) -> bool:
        return self.get_api().is_gateway

    def load_gateway(self, api: Api = Api.UNUSED) -> dict[str, Any]:
        return load_json(self.context.kit / "shared" / "unused" / api.config)

    def prepare(self) -> None:
        pass

    @abstractmethod
    def turn_on(self, api: Api) -> None:
        raise NotImplementedError

    @abstractmethod
    def turn_off(self) -> None:
        raise NotImplementedError
