import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from src.exceptions import SetupError
from src.models import Agent, Api
from src.storage.toml import Toml
from src.switches.base import Switch
from src.utils import load_json, load_output, load_text, save_bytes, save_json


class CodexSwitch(Switch):
    agent: Agent = Agent.CODEX
    command: str = "unused on or exp on in codex switches new windows any time"

    @property
    def config(self) -> Path:
        return self.context.home / ".codex" / "config.toml"

    def get_catalog(self, api: Api) -> Path:
        return self.context.state / "run" / f"{api.key}-codex.json"

    def get_own(self, text: str) -> str:
        record = load_json(self.record)
        if not record:
            return text
        toml = Toml(text)
        for table, key, old in record["values"]:
            if old is None:
                toml.drop(table, key)
            elif toml.has_table(table):
                toml.set(table, key, old)
        for table in record["tables"]:
            toml.drop_empty(table)
        return toml.get_text()

    def turn_on(self, api: Api) -> None:
        text = load_text(self.config)
        gateway = self.load_gateway(api)
        catalog = self.get_catalog(api)
        save_json(catalog, {"models": self._get_catalog(api, gateway)})
        toml = Toml(text)
        wanted = self._build(api, gateway, catalog, toml, text)
        record: dict[str, Any] = {
            "api": api.key,
            "values": [[table, key, toml.get(table, key)] for table, key, _ in wanted],
            "tables": list(dict.fromkeys(table for table, _, _ in wanted if not toml.has_table(table))),
        }
        for table, key, value in wanted:
            toml.set(table, key, value)
        save_json(self.record, record)
        self.context.backup.save(self.config)
        save_bytes(self.config, toml.get_text().encode("utf-8"))

    def turn_off(self) -> None:
        own = self.get_own(load_text(self.config))
        self.context.backup.save(self.config)
        save_bytes(self.config, own.encode("utf-8"))
        self.record.unlink()
        self.add_commands()

    def add_commands(self) -> bool:
        if self.is_on():
            return False
        text = load_text(self.config)
        toml = Toml(text)
        path = self.get_catalog(Api.OWN)
        value = json.dumps(path.as_posix())
        if toml.get("", "model_catalog_json") not in (None, value):
            return False
        models = [
            {
                **{key: value for key, value in model.items() if key != "tool_mode"},
                **({"use_responses_lite": False} if model.get("tool_mode") == "code_mode_only" else {}),
                "service_tiers": [*(model.get("service_tiers") or []), *self._get_commands(Api.OWN)],
            }
            for model in self._get_bundled()
        ]
        if not models:
            return False
        is_new = load_json(path) != {"models": models} or toml.get("", "model_catalog_json") is None
        if not is_new or self.context.is_preview:
            return is_new
        save_json(path, {"models": models})
        toml.set("", "model_catalog_json", value)
        if toml.get_text() != text:
            self.context.backup.save(self.config)
            save_bytes(self.config, toml.get_text().encode("utf-8"))
        return True

    def _get_commands(self, current: Api) -> list[dict[str, str]]:
        commands = [
            {
                "id": "own" if api is current else api.key,
                "name": api.key,
                "description": "go back to your own login" if api is current else f"switch to {api.title}",
            }
            for api in sorted((Api.UNUSED, Api.EXP), key=lambda api: api is not current)
        ]
        name = "standard" if current is Api.OWN else f"on-{current.key}"
        return [{"id": "default", "name": name, "description": f"stay on {current.title}"}, *commands]

    def _get_bundled(self) -> list[dict[str, Any]]:
        program = shutil.which("codex")
        if not program:
            raise SetupError("codex not found")
        return load_output([program, "debug", "models", "--bundled"]).get("models", [])

    def _build(
        self,
        api: Api,
        gateway: dict[str, Any],
        catalog: Path,
        toml: Toml,
        text: str,
    ) -> list[tuple[str, str, str]]:
        effort = toml.get("", "model_reasoning_effort")
        if effort not in ('"low"', '"medium"', '"high"'):
            effort = '"medium"'
        servers: list[str] = re.findall(r"(?m)^\[mcp_servers\.([\w-]+)\]", text)
        arguments = ["-B", self.tool.as_posix(), "key", api.key]
        base = str(gateway["url"]).rstrip("/")
        base_url = base if base.endswith("/v1") else f"{base}/v1"
        values: dict[str, dict[str, Any]] = {
            "": {
                "model_provider": api.key,
                "model": gateway["model"],
                "review_model": gateway["smart"],
                "model_catalog_json": catalog.as_posix(),
                "web_search": "disabled",
                "service_tier": "default",
            },
            f"model_providers.{api.key}": {
                "name": api.title,
                "base_url": base_url,
                "wire_api": "responses",
            },
            f"model_providers.{api.key}.auth": {"command": Path(sys.executable).as_posix(), "args": arguments},
            "agents": {"enabled": False},
            "features": {"apps": False, "multi_agent_v2": False, "goals": False},
            "tools.experimental_request_user_input": {"enabled": False},
            "mcp_servers.codex_tui": {"command": "cmd", "enabled": False},
            **{f"mcp_servers.{server}": {"enabled": False} for server in servers},
        }
        wanted = [
            (table, key, json.dumps(value, ensure_ascii=False))
            for table, keys in values.items()
            for key, value in keys.items()
        ]
        return [*wanted, ("", "model_reasoning_effort", effort)]

    def _get_catalog(self, api: Api, gateway: dict[str, Any]) -> list[dict[str, Any]]:
        models: dict[str, str] = gateway.get("models", {})
        if not models:
            raise SetupError(f"no {api.title} models found")
        bundled = self._get_bundled()
        template: dict[str, Any] | None = next(
            (
                model
                for model in bundled
                if model.get("visibility") == "list" and not model.get("tool_mode") and not model.get("use_responses_lite")
            ),
            None,
        )
        if template is None:
            raise SetupError("this codex version has no model to copy, update the codex switch")
        prompt = [
            line
            for line in template["base_instructions"].replace(" based on GPT-5", "").split("\n")
            if "apply_patch" not in line
        ]
        shared: dict[str, Any] = {
            **template,
            "base_instructions": "\n".join([*prompt, "", "There is no apply_patch tool here. Create and edit files with shell commands."]),
            "model_messages": None,
            "apply_patch_tool_type": None,
            "supports_search_tool": False,
            "support_verbosity": False,
            "default_verbosity": None,
            "supported_reasoning_levels": [
                level for level in template["supported_reasoning_levels"] if level["effort"] in ("low", "medium", "high")
            ],
            "context_window": gateway["context"],
            "max_context_window": gateway["context"],
            "upgrade": None,
            "availability_nux": None,
            "service_tiers": self._get_commands(api),
            "additional_speed_tiers": [],
        }
        contexts: dict[str, int] = gateway.get("contexts", {})
        return [
            {
                **shared,
                "slug": model,
                "display_name": label,
                "description": f"{label} on {api.title}",
                "priority": order,
                "context_window": contexts.get(model, gateway["context"]),
                "max_context_window": contexts.get(model, gateway["context"]),
            }
            for order, (model, label) in enumerate(models.items())
        ]
