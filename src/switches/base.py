from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from kit.shared.unused.src.network.catalog import find_key, load_gateway_config
from src.exceptions import SetupError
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

    def load_gateway(
        self,
        api: Api = Api.UNUSED,
        max_age: float = 0,
        allow_empty: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any]:
        if api.config:
            return load_json(self.context.kit / "shared" / "unused" / api.config)
        url = api.get_url()
        key, _ = find_key(self.context.home, api.key_file, api.env_key, api is Api.UNUSED, url)
        try:
            return load_gateway_config(
                self.context.home,
                api.key,
                url,
                key,
                api.context,
                api.output,
                max_age=max_age,
                allow_empty=allow_empty,
                cache_only=cache_only,
                should_cache=not self.context.is_preview,
            )
        except ValueError as error:
            raise SetupError(str(error)) from error

    def prepare(self) -> None:
        pass

    @abstractmethod
    def turn_on(self, api: Api) -> None:
        raise NotImplementedError

    @abstractmethod
    def turn_off(self) -> None:
        raise NotImplementedError
