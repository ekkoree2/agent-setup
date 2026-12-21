import copy
import sys
from pathlib import Path
from typing import Any

from src.exceptions import SetupError
from src.models import Agent, Api
from src.switches.base import Switch
from src.utils import load_json, restore_keys, save_bytes, save_json


class ClaudeSwitch(Switch):
    agent: Agent = Agent.CLAUDE
    command: str = "/unused or /exp in claude switches any time"

    @property
    def advisor(self) -> Path:
        return self.context.claude / "agents" / "unused-advisor.md"

    def get_pick(self, api: Api) -> Path:
        if api is Api.UNUSED:
            return self.context.state / "switch" / f"{self.agent.key}-pick.json"
        return self.context.state / "switch" / f"{self.agent.key}-{api.key}-pick.json"

    def get_own(self, live: dict[str, Any]) -> dict[str, Any]:
        record = load_json(self.record)
        if not record:
            return live
        own = copy.deepcopy(live)
        wrote, old = record["wrote"], record["old"]
        restore_keys(own, old, [key for key in wrote if key != "env"])
        env: dict[str, str] = own.setdefault("env", {})
        restore_keys(env, old.get("env", {}), list(wrote["env"]))
        if not env and "env" not in old:
            del own["env"]
        return own

    def turn_on(self, api: Api) -> None:
        live = load_json(self.context.settings)
        gateway = self.load_gateway(api)
        wrote = self._build(api, gateway)
        saved = load_json(self.get_pick(api))
        model = str(saved.get("model") or "")
        if model in gateway.get("models", {}):
            wrote["model"] = model
            effort = str(saved.get("effort") or "")
            if effort == "max":
                effort = "xhigh"
            if effort:
                models: dict[str, Any] = dict(live.get("modelSettings") or {})
                entry = dict(models.get(model) or {})
                entry["effortLevel"] = effort
                models[model] = entry
                wrote["modelSettings"] = models
        old: dict[str, Any] = {key: live[key] for key in wrote if key in live}
        if "env" in old:
            old["env"] = {name: value for name, value in old["env"].items() if name in wrote["env"]}
        save_json(self.record, {"api": api.key, "wrote": wrote, "old": old})
        self.context.backup.save(self.context.settings)
        save_json(self.context.settings, {**live, **wrote, "env": {**live.get("env", {}), **wrote["env"]}})
        self.context.backup.save(self.advisor)
        save_bytes(self.advisor, (self.context.kit / "claude" / "agents" / self.advisor.name).read_bytes())

    def turn_off(self) -> None:
        api = self.get_api()
        live = load_json(self.context.settings)
        model = str(live.get("model") or "")
        effort = str((live.get("modelSettings") or {}).get(model, {}).get("effortLevel") or "")
        if model:
            save_json(self.get_pick(api), {"model": model, "effort": effort})
        wrote: dict[str, str] = load_json(self.record)["wrote"]["env"]
        own = self.get_own(live)
        env: dict[str, str] = own.get("env", {})
        sticky = ("ANTHROPIC_BASE_URL", "ANTHROPIC_DEFAULT_")
        blank = {name: "" for name in wrote if name.startswith(sticky) and name not in env}
        self.context.backup.save(self.context.settings)
        save_json(self.context.settings, {**own, "env": {**env, **blank}})
        self.context.backup.save(self.advisor)
        self.advisor.unlink(missing_ok=True)
        self.record.unlink()

    def _build(self, api: Api, gateway: dict[str, Any]) -> dict[str, Any]:
        models: dict[str, str] = gateway.get("models", {})
        model = str(gateway.get("model") or "")
        smart = str(gateway.get("smart") or "")
        if not models or model not in models or smart not in models:
            raise SetupError(f"no {api.title} models found")
        options: list[dict[str, str]] = []
        for name, label in models.items():
            option = {"model": name, "label": label, "description": api.title}
            if not name.startswith("claude-"):
                option["behavesAs"] = "claude-opus-4-7"
            options.append(option)
        blank = (
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN",
            "ANTHROPIC_CUSTOM_HEADERS",
            "ANTHROPIC_MODEL",
            "CLAUDE_CODE_OAUTH_TOKEN",
            "CLAUDE_CODE_USE_BEDROCK",
            "CLAUDE_CODE_USE_FOUNDRY",
            "CLAUDE_CODE_USE_VERTEX",
        )
        env: dict[str, str] = {
            **{name: "" for name in blank},
            "ANTHROPIC_BASE_URL": gateway["url"],
            "CLAUDE_CODE_DISABLE_ADVISOR_TOOL": "1",
            "CLAUDE_CODE_DISABLE_1M_CONTEXT": "1",
            **{f"ANTHROPIC_DEFAULT_{tier}_MODEL": smart for tier in ("OPUS", "FABLE")},
            **{f"ANTHROPIC_DEFAULT_{tier}_MODEL": model for tier in ("SONNET", "HAIKU")},
            "AGENT_SETUP_JUDGE_MODEL": gateway.get("judge") or "",
            **gateway.get("claude_env", {}),
        }
        return {
            "model": model,
            "apiKeyHelper": f'"{Path(sys.executable).as_posix()}" -B "{self.tool.as_posix()}" key {api.key}',
            "env": env,
            "modelPicker": {"replaceBuiltInOptions": True, "options": options},
        }
