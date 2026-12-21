import threading
from pathlib import Path
from typing import Any

from src.models import Config, Gateway
from src.modules.base import Launcher
from src.network.bridge import Bridge, Route
from src.network.web import Web
from src.utils import load_json, restore_keys, save_json


class Agy(Launcher):
    name: str = "agy"

    def __init__(
        self,
        home: Path,
        gateway: Gateway,
        config: Config,
        key: str,
        arguments: list[str],
        web: Web | None = None,
        backup: Route | None = None,
    ) -> None:
        super().__init__(home, gateway, config, key, arguments)
        self.path: Path = home / ".gemini" / "antigravity-cli" / "settings.json"
        self.old: dict[str, Any] = load_json(self.path)
        self.is_gui: bool = arguments[:1] == ["acp"]
        self.bridge: Bridge = Bridge(gateway, config, key, self.is_gui, web, backup)
        if self.is_gui:
            self.overlay = self.path.parent / f"{gateway.key}-gui" / "settings.json"

    @staticmethod
    def is_local(arguments: list[str]) -> bool:
        local = (
            "agent",
            "agents",
            "changelog",
            "conversations",
            "help",
            "install",
            "login",
            "logout",
            "mcp",
            "mic-serve",
            "models",
            "plugin",
            "plugins",
            "remote-control",
            "server",
            "update",
            "usage",
            "--help",
            "-h",
            "--version",
        )
        is_login = arguments[:1] == ["acp"] and any(part in ("--login", "--help", "-h") for part in arguments)
        return is_login or (bool(arguments) and arguments[0] in local)

    def get_command(self, program: str) -> list[str]:
        label = self.config.models.get(self.config.model, self.config.model)
        models = {
            text: {
                "modelName": f"{self.gateway.prefix}{model}",
                "label": text,
                "maxTokens": self.config.get_context(model),
                "maxOutputTokens": self.config.get_output(model),
            }
            for model, text in self.config.models.items()
        }
        data = {"modelProvider": "gemini", "model": label, "customModelsConfig": {"customModels": models}}
        if self.is_gui:
            data = {**self.old, **data}
        if load_json(self.overlay) != data:
            save_json(self.overlay, data)
        threading.Thread(target=self.bridge.serve_forever, daemon=True).start()
        if self.is_gui:
            return [program, *self.arguments, "--cli_dir_name", self.overlay.parent.name]
        extra = [] if any(part in ("--server", "--no-server") for part in self.arguments) else ["--no-server"]
        return [program, *extra, "--settings", str(self.overlay), "--model", label, *self.arguments]

    def get_env(self, env: dict[str, str]) -> dict[str, str]:
        clean = {name: value for name, value in env.items() if name not in ("GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI")}
        return {
            **clean,
            "GEMINI_API_KEY": self.bridge.token,
            "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{self.bridge.server_port}",
        }

    def restore(self) -> None:
        if self.is_gui:
            return
        live = load_json(self.path)
        keys = [key for key in ("modelProvider", "customModelsConfig") if live.get(key) != self.old.get(key)]
        ours = (*self.config.models, *self.config.models.values())
        prefixes = tuple(item.prefix for item in Gateway)
        model = str(live.get("model"))
        if model != str(self.old.get("model")) and (model in ours or model.startswith(prefixes)):
            keys.append("model")
        restore_keys(self.path, self.old, keys)

    def close(self) -> None:
        self.bridge.shutdown()
        self.bridge.server_close()
        if not self.is_gui:
            super().close()
