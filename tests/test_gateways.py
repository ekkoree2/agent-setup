import json
import os
import subprocess
import sys
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any
from unittest.mock import patch

from kit.shared.unused.src.network.catalog import (
    fetch_models,
    get_cache_path,
    get_prefs_path,
    load_gateway_config,
    parse_models,
    pick_defaults,
    save_prefs,
)
from src.exceptions import SetupError
from src.models import Agent, Api, Context, Pick
from src.modules.impl.settings import Settings
from src.modules.impl.unused import Gateway, SwitchOff, sync_unused_files
from src.storage.backup import Backup
from src.storage.state import load_state
from src.switches.impl.agy import AgySwitch
from src.switches.impl.claude import ClaudeSwitch
from src.switches.impl.codex import CodexSwitch


def _start_server(
    routes: dict[str, dict[str, Any]],
    required_keys: dict[str, str],
) -> tuple[HTTPServer, list[dict[str, str]]]:
    seen: list[dict[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            auth = self.headers.get("Authorization", "")
            agent = self.headers.get("User-Agent", "")
            seen.append({"path": self.path, "auth": auth, "agent": agent})
            for prefix, expected in required_keys.items():
                if self.path.startswith(prefix):
                    if auth != f"Bearer {expected}" or not agent.endswith("-bridge"):
                        self.send_response(401)
                        self.end_headers()
                        return
                    payload = routes.get(self.path)
                    if payload is None:
                        self.send_response(404)
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(payload).encode("utf-8"))
                    return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


class CatalogTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home: Path = Path(temp.name)
        self.kit: Path = Path(__file__).resolve().parents[1] / "kit"

    def test_no_hardcoded_gateway_configs(self) -> None:
        folder = self.kit / "shared" / "unused"
        self.assertFalse((folder / "config.json").exists())
        self.assertFalse((folder / "exp.json").exists())
        self.assertTrue((folder / "web.json").is_file())

    def test_parse_models_filters_non_chat_and_formats_labels(self) -> None:
        payload = {
            "data": [
                {"id": "glm-5.4", "context_length": 256000, "max_output_tokens": 32768},
                {"id": "text-embedding-3-large"},
                {"id": "whisper-1"},
                {"id": "custom-rerank", "type": "rerank"},
                {"id": "kimi-k3.1-pro", "limits": {"context": 131072, "output": 16384}},
                {"id": "org-a/foo-1"},
                {"id": "org-b/foo-1"},
            ]
        }
        models, contexts, outputs = parse_models(payload)
        self.assertEqual(set(models), {"glm-5.4", "kimi-k3.1-pro", "org-a/foo-1", "org-b/foo-1"})
        self.assertEqual(models["glm-5.4"], "GLM 5.4")
        self.assertEqual(models["kimi-k3.1-pro"], "Kimi K3.1 Pro")
        self.assertEqual(len(set(models.values())), len(models))
        self.assertEqual(contexts, {"glm-5.4": 256000, "kimi-k3.1-pro": 131072})
        self.assertEqual(outputs, {"glm-5.4": 32768, "kimi-k3.1-pro": 16384})

        bare, _, _ = parse_models([{"id": "text-embedding-only"}])
        self.assertEqual(list(bare), ["text-embedding-only"])

    def test_pick_defaults_prefers_latest_versions(self) -> None:
        old_models, _, _ = parse_models(
            {
                "data": [
                    {"id": "glm-5.3"},
                    {"id": "kimi-k3.1-pro"},
                    {"id": "deepseek-v4.1-flash"},
                    {"id": "deepseek-v4.1"},
                    {"id": "qwen-3.6-plus"},
                ]
            }
        )
        self.assertEqual(pick_defaults(old_models), ("glm-5.3", "kimi-k3.1-pro", "deepseek-v4.1-flash"))

        newer_models, _, _ = parse_models(
            {
                "data": [
                    {"id": "glm-5.3"},
                    {"id": "glm-5.4"},
                    {"id": "glm-5.10"},
                    {"id": "kimi-k3.1-pro"},
                    {"id": "kimi-k4-pro"},
                    {"id": "deepseek-v4.1-flash"},
                    {"id": "deepseek-v5-flash"},
                ]
            }
        )
        self.assertEqual(pick_defaults(newer_models), ("glm-5.10", "kimi-k4-pro", "deepseek-v5-flash"))

        param_models, _, _ = parse_models(
            {
                "data": [
                    {"id": "qwen-3.5-235b-a22b-128k"},
                    {"id": "qwen-3.6-plus"},
                ]
            }
        )
        self.assertEqual(pick_defaults(param_models)[0], "qwen-3.6-plus")

        claude_models, _, _ = parse_models(
            {
                "data": [
                    {"id": "claude-haiku-4-5"},
                    {"id": "claude-sonnet-4-6"},
                    {"id": "claude-opus-4-7"},
                ]
            }
        )
        self.assertEqual(
            pick_defaults(claude_models),
            ("claude-sonnet-4-6", "claude-opus-4-7", "claude-haiku-4-5"),
        )

    def test_fetch_cache_offline_and_prefs(self) -> None:
        routes: dict[str, dict[str, Any]] = {
            "/unused/v1/models": {
                "data": [
                    {"id": "glm-5.4"},
                    {"id": "glm-5.5"},
                    {"id": "kimi-k3.2-pro"},
                    {"id": "deepseek-v4.2-flash"},
                ]
            }
        }
        server, seen = _start_server(routes, {"/unused": "u-secret"})
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}/unused"

        preview = load_gateway_config(self.home, "unused", base, "u-secret", should_cache=False)
        self.assertEqual(preview["model"], "glm-5.5")
        self.assertFalse(get_cache_path(self.home, "unused").exists())

        live = load_gateway_config(self.home, "unused", base, "u-secret")
        self.assertEqual((live["model"], live["smart"], live["judge"]), ("glm-5.5", "kimi-k3.2-pro", "deepseek-v4.2-flash"))
        self.assertEqual(list(live["models"])[:2], ["glm-5.5", "kimi-k3.2-pro"])
        self.assertTrue(get_cache_path(self.home, "unused").is_file())
        self.assertEqual(seen[-1]["agent"], "unused-bridge")
        self.assertEqual(seen[-1]["auth"], "Bearer u-secret")

        before = len(seen)
        cached = load_gateway_config(self.home, "unused", base, "u-secret", max_age=3600)
        self.assertEqual(len(seen), before)
        self.assertEqual(cached["model"], "glm-5.5")

        save_prefs(self.home, "unused", {"model": "glm-5.4", "claude_env": {"CLAUDE_CODE_MAX_OUTPUT_TOKENS": "4096"}})
        overridden = load_gateway_config(self.home, "unused", base, "u-secret", max_age=3600)
        self.assertEqual(overridden["model"], "glm-5.4")
        self.assertEqual(overridden["claude_env"], {"CLAUDE_CODE_MAX_OUTPUT_TOKENS": "4096"})

        routes["/unused/v1/models"] = {"data": [{"id": "glm-5.6"}, {"id": "kimi-k3.2-pro"}]}
        upgraded = load_gateway_config(self.home, "unused", base, "u-secret", max_age=0)
        self.assertEqual(upgraded["model"], "glm-5.6")

        routes.pop("/unused/v1/models")
        offline = load_gateway_config(self.home, "unused", base, "u-secret", max_age=0)
        self.assertEqual(offline["model"], "glm-5.6")

        routes["/unused/v1/models"] = {"data": [{"id": "glm-5.7"}]}
        raw = fetch_models(f"{base}/v1", "u-secret", "unused")
        self.assertEqual(raw["data"][0]["id"], "glm-5.7")

        with self.assertRaises(ValueError):
            load_gateway_config(self.home, "exp", base, "")
        empty = load_gateway_config(self.home, "exp", base, "", allow_empty=True)
        self.assertEqual(empty["models"], {})


class SwitchGatewayTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home: Path = Path(temp.name)
        self.kit: Path = Path(__file__).resolve().parents[1] / "kit"
        routes = {
            "/unused/v1/models": {
                "data": [
                    {"id": "glm-5.6"},
                    {"id": "kimi-k3.5-pro"},
                    {"id": "deepseek-v4.5-flash"},
                ]
            },
            "/exp/v1/models": {
                "data": [
                    {"id": "glm-5.9", "context_length": 256000, "max_output_tokens": 32768},
                    {"id": "qwen-3.8-plus"},
                    {"id": "kimi-k4-pro"},
                    {"id": "glm-5.9-flash"},
                ]
            },
        }
        self.server, self.seen = _start_server(routes, {"/unused": "u-key", "/exp": "e-key"})
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.unused_url: str = f"http://127.0.0.1:{self.server.server_port}/unused"
        self.exp_url: str = f"http://127.0.0.1:{self.server.server_port}/exp"
        self.env: dict[str, str] = {
            "UNUSED_BASE_URL": self.unused_url,
            "EXPLABS_BASE_URL": self.exp_url,
            "UNUSED_API_KEY": "u-key",
            "EXPLABS_API_KEY": "e-key",
        }

    def _make_context(self, is_preview: bool = False, pick: Pick | None = None) -> Context:
        return Context(
            home=self.home,
            kit=self.kit,
            backup=Backup(self.home),
            agents=tuple(Agent),
            is_preview=is_preview,
            is_forced=False,
            pick=pick or Pick(),
        )

    def test_claude_switch_unused_exp_and_back(self) -> None:
        context = self._make_context()
        switch = ClaudeSwitch(context)
        context.settings.parent.mkdir(parents=True, exist_ok=True)
        context.settings.write_text(json.dumps({"model": "sonnet", "env": {"KEEP": "1"}}), encoding="utf-8")

        with patch.dict(os.environ, self.env):
            switch.turn_on(Api.UNUSED)
            live = json.loads(context.settings.read_text(encoding="utf-8"))
            self.assertEqual(live["env"]["ANTHROPIC_BASE_URL"], self.unused_url)
            self.assertEqual(live["env"]["ANTHROPIC_DEFAULT_SONNET_MODEL"], "glm-5.6")
            self.assertEqual(live["env"]["ANTHROPIC_DEFAULT_OPUS_MODEL"], "kimi-k3.5-pro")
            self.assertEqual(live["env"]["AGENT_SETUP_JUDGE_MODEL"], "deepseek-v4.5-flash")
            self.assertIn("key unused", live["apiKeyHelper"])
            self.assertEqual(live["model"], "glm-5.6")
            self.assertEqual([item["model"] for item in live["modelPicker"]["options"]][:2], ["glm-5.6", "kimi-k3.5-pro"])

            switch.turn_off()
            switch.turn_on(Api.EXP)
            live = json.loads(context.settings.read_text(encoding="utf-8"))
            self.assertEqual(live["env"]["ANTHROPIC_BASE_URL"], self.exp_url)
            self.assertEqual(live["env"]["ANTHROPIC_DEFAULT_SONNET_MODEL"], "glm-5.9")
            self.assertEqual(live["env"]["ANTHROPIC_DEFAULT_OPUS_MODEL"], "kimi-k4-pro")
            self.assertEqual(live["env"]["AGENT_SETUP_JUDGE_MODEL"], "glm-5.9-flash")
            self.assertIn("key exp", live["apiKeyHelper"])

            switch.turn_off()
            restored = json.loads(context.settings.read_text(encoding="utf-8"))
            self.assertEqual(restored["model"], "sonnet")
            self.assertEqual(restored["env"]["KEEP"], "1")
            self.assertEqual(restored["env"]["ANTHROPIC_BASE_URL"], "")
            self.assertNotIn("apiKeyHelper", restored)

    def test_codex_switch_unused_exp_and_back(self) -> None:
        context = self._make_context()
        switch = CodexSwitch(context)
        switch.config.parent.mkdir(parents=True, exist_ok=True)
        switch.config.write_text('model = "gpt-5"\nmodel_reasoning_effort = "high"\n', encoding="utf-8")
        bundled = {
            "models": [
                {
                    "slug": "gpt-5",
                    "visibility": "list",
                    "base_instructions": "Use tools.\nUse apply_patch for edits.",
                    "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}, {"effort": "high"}, {"effort": "xhigh"}],
                },
                {
                    "slug": "gpt-6.3-astra",
                    "visibility": "list",
                    "tool_mode": "code_mode_only",
                    "use_responses_lite": True,
                    "base_instructions": "Use tools.",
                    "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}, {"effort": "high"}, {"effort": "xhigh"}],
                },
            ]
        }

        with (
            patch.dict(os.environ, self.env),
            patch("src.switches.impl.codex.shutil.which", return_value="codex.exe"),
            patch("src.switches.impl.codex.load_output", return_value=bundled),
        ):
            switch.turn_on(Api.UNUSED)
            text = switch.config.read_text(encoding="utf-8")
            self.assertIn('model_provider = "unused"', text)
            self.assertIn('model = "glm-5.6"', text)
            self.assertIn('review_model = "kimi-k3.5-pro"', text)
            self.assertIn(f'base_url = "{self.unused_url}/v1"', text)
            catalog = json.loads(switch.get_catalog(Api.UNUSED).read_text(encoding="utf-8"))
            self.assertEqual([item["slug"] for item in catalog["models"]][:2], ["glm-5.6", "kimi-k3.5-pro"])

            switch.turn_off()
            switch.turn_on(Api.EXP)
            text = switch.config.read_text(encoding="utf-8")
            self.assertIn('model_provider = "exp"', text)
            self.assertIn('model = "glm-5.9"', text)
            self.assertIn('review_model = "kimi-k4-pro"', text)
            self.assertIn(f'base_url = "{self.exp_url}/v1"', text)
            catalog = json.loads(switch.get_catalog(Api.EXP).read_text(encoding="utf-8"))
            by_slug = {item["slug"]: item for item in catalog["models"]}
            self.assertEqual(by_slug["glm-5.9"]["context_window"], 256000)
            self.assertEqual(by_slug["kimi-k4-pro"]["context_window"], 200000)

            switch.turn_off()
            restored = switch.config.read_text(encoding="utf-8")
            self.assertIn('model = "gpt-5"', restored)
            self.assertNotIn("model_provider", restored)
            own = json.loads(switch.get_catalog(Api.OWN).read_text(encoding="utf-8"))
            self.assertTrue(all("tool_mode" not in model for model in own["models"]))
            own_by_slug = {item["slug"]: item for item in own["models"]}
            self.assertFalse(own_by_slug["gpt-6.3-astra"]["use_responses_lite"])
            self.assertNotIn("use_responses_lite", own_by_slug["gpt-5"])
            for models, wanted in ((catalog["models"], ["on-exp default", "exp own", "unused unused"]), (own["models"], ["standard default", "unused unused", "exp exp"])):
                for model in models:
                    names = [f"{item['name']} {item['id']}" for item in model["service_tiers"][-3:]]
                    self.assertEqual(names, wanted)
            self.assertIn("own-codex.json", restored)
            self.assertFalse(switch.add_commands())
            switch.config.write_text('model_catalog_json = "mine.json"\n', encoding="utf-8")
            self.assertFalse(switch.add_commands())
            self.assertIn("mine.json", switch.config.read_text(encoding="utf-8"))

    def test_agy_switch_unused_exp_and_back(self) -> None:
        context = self._make_context()
        switch = AgySwitch(context)
        with patch.object(AgySwitch, "prepare"), patch.dict(os.environ, self.env):
            switch.turn_on(Api.UNUSED)
            self.assertEqual(switch.get_api(), Api.UNUSED)
            self.assertTrue(get_cache_path(self.home, "unused").is_file())
            self.assertIn("agy --api unused", switch.shim.read_text(encoding="oem"))

            switch.turn_off()
            switch.turn_on(Api.EXP)
            self.assertEqual(switch.get_api(), Api.EXP)
            self.assertTrue(get_cache_path(self.home, "exp").is_file())
            self.assertIn("agy --api exp", switch.shim.read_text(encoding="oem"))

            switch.turn_off()
            self.assertEqual(switch.get_api(), Api.OWN)
            self.assertFalse(switch.shim.exists())

        with patch.object(AgySwitch, "prepare"), patch.dict(
            os.environ,
            {"UNUSED_BASE_URL": self.unused_url, "UNUSED_API_KEY": ""},
            clear=False,
        ):
            get_cache_path(self.home, "unused").unlink(missing_ok=True)
            with self.assertRaises(SetupError):
                switch.turn_on(Api.UNUSED)

    def test_gateway_step_writes_prefs_and_drops_stale_configs(self) -> None:
        context = self._make_context(pick=Pick(gateway_models={Api.EXP: "qwen-3.8-plus"}))
        stale_dir = context.state / "unused"
        stale_dir.mkdir(parents=True, exist_ok=True)
        for name in ("config.json", "exp.json"):
            (stale_dir / name).write_text("{}", encoding="utf-8")

        sync_unused_files(context)
        self.assertFalse((stale_dir / "config.json").exists())
        self.assertFalse((stale_dir / "exp.json").exists())

        for name in ("config.json", "exp.json"):
            (stale_dir / name).write_text("{}", encoding="utf-8")
        list(SwitchOff(context).apply())
        self.assertFalse((stale_dir / "config.json").exists())
        self.assertFalse((stale_dir / "exp.json").exists())

        with patch.dict(os.environ, self.env):
            preview = self._make_context(is_preview=True, pick=Pick(gateway_models={Api.EXP: "qwen-3.8-plus"}))
            list(Gateway(preview).apply())
            self.assertFalse(get_prefs_path(self.home, "exp").exists())
            self.assertFalse(get_cache_path(self.home, "exp").exists())

            list(Gateway(context).apply())
            prefs = json.loads(get_prefs_path(self.home, "exp").read_text(encoding="utf-8"))
            self.assertEqual(prefs, {"model": "qwen-3.8-plus"})
            self.assertFalse((self.kit / "shared" / "unused" / "exp.json").exists())

            reset = self._make_context(pick=Pick(gateway_models={Api.EXP: "glm-5.9"}))
            list(Gateway(reset).apply())
            self.assertFalse(get_prefs_path(self.home, "exp").exists())

    def test_unused_cli_key_and_agy_launcher(self) -> None:
        context = self._make_context()
        sync_unused_files(context)
        tool = context.state / "unused" / "main.py"
        before = len(self.seen)
        env = {**os.environ, **self.env, "USERPROFILE": str(self.home), "HOME": str(self.home)}
        for api_key, expected in (("unused", "u-key"), ("exp", "e-key")):
            run = subprocess.run(
                [sys.executable, "-B", str(tool), "key", api_key],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(run.stdout.strip(), expected)
        self.assertEqual(len(self.seen), before)

        with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules):
            for key in [name for name in sys.modules if name == "src" or name.startswith("src.")]:
                del sys.modules[key]
            sys.path.insert(0, str(self.kit / "shared" / "unused"))
            from src.models import Config as UnusedConfig
            from src.models import Gateway as UnusedGateway
            from src.modules.impl.agy import Agy

            self.assertTrue(Agy.is_local(["login"]))
            self.assertTrue(Agy.is_local(["logout"]))
            self.assertTrue(Agy.is_local(["server", "status"]))
            self.assertTrue(Agy.is_local(["usage"]))
            self.assertFalse(Agy.is_local(["-p", "hi"]))

            cfg = UnusedConfig(
                url=self.exp_url,
                model="glm-5.9",
                smart="kimi-k4-pro",
                context=200000,
                output=16384,
                claude_env={},
                models={"glm-5.9": "GLM 5.9", "kimi-k4-pro": "Kimi K4 Pro"},
                contexts={"glm-5.9": 256000},
                outputs={"glm-5.9": 32768},
            )
            launcher = Agy(self.home, UnusedGateway.EXP, cfg, "e-key", ["-p", "hi"])
            self.addCleanup(launcher.close)
            command = launcher.get_command("agy.exe")
            self.assertIn("--no-server", command)
            overlay = json.loads(launcher.overlay.read_text(encoding="utf-8"))
            self.assertEqual(overlay["customModelsConfig"]["customModels"]["GLM 5.9"]["maxTokens"], 256000)
            self.assertEqual(overlay["customModelsConfig"]["customModels"]["GLM 5.9"]["maxOutputTokens"], 32768)

    def test_state_and_settings_save(self) -> None:
        with patch.dict(os.environ, self.env):
            state = load_state(self.home, self.kit)
            self.assertEqual(state.gateways[Api.UNUSED]["model"], "glm-5.6")
            self.assertEqual(state.gateways[Api.EXP]["model"], "glm-5.9")
            self.assertEqual(state.key_states[Api.UNUSED], "env")
            self.assertEqual(state.key_states[Api.EXP], "env")

        with patch.dict(
            os.environ,
            {
                "UNUSED_BASE_URL": self.unused_url,
                "EXPLABS_BASE_URL": self.exp_url,
                "UNUSED_API_KEY": "",
                "EXPLABS_API_KEY": "",
            },
            clear=False,
        ):
            get_cache_path(self.home, "unused").unlink(missing_ok=True)
            get_cache_path(self.home, "exp").unlink(missing_ok=True)
            empty_state = load_state(self.home, self.kit)
            self.assertEqual(empty_state.gateways[Api.UNUSED]["models"], {})
            self.assertEqual(empty_state.gateways[Api.EXP]["models"], {})

        agy_path = self.home / ".gemini" / "antigravity-cli" / "settings.json"
        agy_path.parent.mkdir(parents=True, exist_ok=True)
        agy_path.write_text(json.dumps({"model": "exp-glm-5.9"}), encoding="utf-8")
        temp_kit = self.home / "kit"
        temp_kit.mkdir()
        (temp_kit / "settings.json").write_text(
            json.dumps({"force": {}, "fill": {}, "agy": {"model": "Gemini 4 Neon (Medium)"}}),
            encoding="utf-8",
        )
        context = Context(self.home, temp_kit, Backup(self.home), (Agent.AGY,), False, False)
        list(Settings(context).save())
        saved = json.loads((temp_kit / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["agy"]["model"], "Gemini 4 Neon (Medium)")

    def test_catalog_version_treats_mmdd_as_date(self) -> None:
        from kit.shared.unused.src.network.catalog import _get_version

        self.assertGreater(_get_version("deepseek-v4.5-pro"), _get_version("deepseek-v4-pro-0813"))
        self.assertGreater(_get_version("deepseek-v4-pro-0813"), _get_version("deepseek-v4-pro-0528"))
        self.assertGreater(_get_version("deepseek-v4.1.2-flash"), _get_version("deepseek-v4.1-flash-1214"))
        self.assertGreater(_get_version("deepseek-v4.1-flash-1214"), _get_version("deepseek-v4.1-flash-1017"))


if __name__ == "__main__":
    unittest.main()
