import msvcrt
import os
import sys
from typing import Any

from src.models import Agent, Api, Effort, Family, Mode, Pair, Pick, State
from src.storage.state import clear_gateway_key, get_key_state, load_gateway_state, save_gateway_key
from src.utils import get_value


class Menu:
    def __init__(self, state: State) -> None:
        self.state: State = state
        self.apis: dict[Agent, Api] = dict(state.apis)
        self.gateway: Api = self._get_default_gateway()
        self.pick: Pick = Pick()
        self.agents: list[Agent] = list(Agent)
        self.selected: set[Agent] = set(Agent)
        self.actions: tuple[Mode, ...] = (Mode.SETUP, Mode.APPLY, Mode.PREVIEW, Mode.SAVE, Mode.USAGE)
        self.action: Mode = Mode.SETUP
        self.is_action_pinned: bool = False
        self.focus: str = f"agent:{Agent.CLAUDE.key}"
        self.is_forced: bool = False
        self.notice: str = ""
        self.notice_color: str = "91"
        self.has_color: bool = sys.stdout.isatty()
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if self.has_color:
            os.system("")

    def reload(self, state: State, clear_picks: bool = True) -> None:
        self.state = state
        if clear_picks:
            self.apis = dict(state.apis)
            self.gateway = self._get_default_gateway()
            self.pick = Pick()
            self.is_action_pinned = False
            self.action = Mode.SETUP
        self._sync_default_action()

    def _get_default_gateway(self) -> Api:
        active = [api for api in self.state.apis.values() if api.is_gateway]
        if Api.EXP in active and Api.UNUSED not in active:
            return Api.EXP
        return Api.UNUSED

    def _paint(self, text: str, code: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.has_color else text

    def _get_setting(self, *keys: str) -> str:
        sources = (self.state.kit,) if self.is_forced else (self.state.live, self.state.kit)
        return str(get_value(sources, keys) or "")

    def _get_saved_pair(self) -> Pair | None:
        saved = (self._get_setting("model"), self._get_setting("advisorModel"))
        return next((pair for pair in Pair if (pair.model, pair.advisor) == saved), None)

    def _get_families(self) -> tuple[Family, ...]:
        pair = self.pick.pair or self._get_saved_pair()
        return pair.families if pair else tuple(Family)

    def _get_base_effort(self, family: Family) -> str:
        return self._get_setting("modelSettings", family.model, "effortLevel")

    def _get_effort(self, family: Family) -> str:
        if family in self.pick.efforts:
            return self.pick.efforts[family].value
        return self._get_base_effort(family)

    def _get_base_codex(self) -> str:
        return self.state.codex[1] if self.is_forced else (self.state.codex[0] or self.state.codex[1])

    def _get_codex_effort(self) -> str:
        if self.pick.codex_effort:
            return self.pick.codex_effort.value
        return self._get_base_codex()

    def _get_base_agy(self) -> str:
        model = self.state.agy[1] if self.is_forced else (self.state.agy[0] or self.state.agy[1])
        found = Effort.from_agy(model)
        return found.value if found else model

    def _get_agy_effort(self) -> str:
        if self.pick.agy_effort:
            return self.pick.agy_effort.value
        return self._get_base_agy()

    def _get_gateway(self, api: Api | None = None) -> dict[str, Any]:
        return self.state.gateways.get(api or self.gateway, {})

    def _get_gateway_models(self, api: Api | None = None) -> list[tuple[str, str]]:
        models = self._get_gateway(api).get("models", {})
        if not isinstance(models, dict):
            return []
        return [(str(key), str(label)) for key, label in models.items()]

    def _get_gateway_value(self, field: str, api: Api | None = None) -> str:
        target = api or self.gateway
        picked = self.pick.gateway_models.get(target) if field == "model" else self.pick.gateway_smarts.get(target)
        return picked or str(self._get_gateway(target).get(field) or "")

    def _get_gateway_label(self, model_id: str, api: Api | None = None) -> str:
        target = api or self.gateway
        models = self._get_gateway(target).get("models", {})
        if isinstance(models, dict) and model_id in models:
            return str(models[model_id])
        if model_id:
            return model_id
        if target in Api.get_gateways() and not self.state.key_states.get(target):
            return "set api key"
        return "no models"

    def _step_effort(self, now: str, delta: int) -> Effort:
        values = [effort.value for effort in Effort]
        if now in values:
            position = (values.index(now) + delta) % len(values)
        else:
            position = 0 if delta > 0 else len(values) - 1
        return Effort(values[position])

    def _step_pair(self, delta: int) -> None:
        self.selected.add(Agent.CLAUDE)
        saved = self._get_saved_pair()
        options: list[Pair | None] = list(Pair) if saved else [None, *Pair]
        current = self.pick.pair if self.pick.pair is not None else saved
        position = options.index(current) if current in options else 0
        chosen = options[(position + delta) % len(options)]
        self.pick.pair = None if chosen == saved else chosen
        self._sync_default_action()

    def _step_family(self, family: Family, delta: int) -> None:
        self.selected.add(Agent.CLAUDE)
        chosen = self._step_effort(self._get_effort(family), delta)
        if chosen.value == self._get_base_effort(family):
            self.pick.efforts.pop(family, None)
        else:
            self.pick.efforts[family] = chosen
        self._sync_default_action()

    def _step_codex(self, delta: int) -> None:
        self.selected.add(Agent.CODEX)
        chosen = self._step_effort(self._get_codex_effort(), delta)
        self.pick.codex_effort = None if chosen.value == self._get_base_codex() else chosen
        self._sync_default_action()

    def _step_agy(self, delta: int) -> None:
        self.selected.add(Agent.AGY)
        chosen = self._step_effort(self._get_agy_effort(), delta)
        self.pick.agy_effort = None if chosen.value == self._get_base_agy() else chosen
        self._sync_default_action()

    def _step_gateway_api(self, delta: int) -> None:
        gateways = Api.get_gateways()
        position = (gateways.index(self.gateway) + delta) % len(gateways)
        self.gateway = gateways[position]

    def _step_gateway(self, field: str, delta: int) -> None:
        api = self.gateway
        models = self._get_gateway_models(api)
        if not models:
            if not self.state.key_states.get(api):
                self.notice = f"set {api.title} api key first to load models"
            else:
                self.notice = f"no {api.title} models loaded — press r to reload"
            self.notice_color = "93"
            return
        ids = [item[0] for item in models]
        base = str(self._get_gateway(api).get(field) or "")
        current = self._get_gateway_value(field, api)
        position = (ids.index(current) + delta) % len(ids) if current in ids else 0
        chosen = ids[position]
        bucket = self.pick.gateway_models if field == "model" else self.pick.gateway_smarts
        if chosen == base:
            bucket.pop(api, None)
        else:
            bucket[api] = chosen
        self._sync_default_action()

    def _step_api(self, agent: Agent, delta: int) -> None:
        order = tuple(api for api in Api if api.fits(agent))
        position = (order.index(self.apis[agent]) + delta) % len(order)
        chosen = order[position]
        self.apis[agent] = chosen
        if chosen in Api.get_gateways():
            self.gateway = chosen
        self.selected.add(agent)
        self._sync_default_action()

    def _step_all_apis(self) -> None:
        targets = [agent for agent in self.agents if agent in self.selected] or self.agents
        order = tuple(api for api in Api if all(api.fits(agent) for agent in targets))
        current = {self.apis[agent] for agent in targets}
        if len(current) == 1:
            chosen = order[(order.index(next(iter(current))) + 1) % len(order)]
        else:
            chosen = Api.UNUSED if any(self.apis[agent] is Api.OWN for agent in targets) else Api.OWN
        for agent in targets:
            self.apis[agent] = chosen
            self.selected.add(agent)
        if chosen in Api.get_gateways():
            self.gateway = chosen
        self._sync_default_action()

    def _count_pending(self) -> int:
        total = 0
        for agent in self.selected:
            if self.apis[agent] != self.state.apis.get(agent, Api.OWN):
                total += 1
        if Agent.CLAUDE in self.selected:
            if self.pick.pair is not None:
                total += 1
            shown = self._get_families()
            total += sum(1 for family in self.pick.efforts if family in shown)
        if Agent.CODEX in self.selected and self.pick.codex_effort is not None:
            total += 1
        if Agent.AGY in self.selected and self.pick.agy_effort is not None:
            total += 1
        total += len(self.pick.gateway_models) + len(self.pick.gateway_smarts)
        return total

    def _sync_default_action(self) -> None:
        if self.is_forced and self.action is Mode.APPLY:
            self.action = Mode.SETUP
            self.is_action_pinned = False
        if self.is_action_pinned:
            return
        all_ready = bool(self.selected) and all(self.state.installed.get(agent, False) for agent in self.selected)
        if self._count_pending() > 0 and self.state.has_setup and all_ready and not self.is_forced:
            self.action = Mode.APPLY
        else:
            self.action = Mode.SETUP

    def _get_rows(self) -> list[tuple[str, str]]:
        rows: list[tuple[str, str]] = [(f"agent:{agent.key}", "agents") for agent in self.agents]
        rows.append(("pair", "models"))
        for family in self._get_families():
            rows.append((f"effort:{family.key}", "models"))
        rows.append(("effort:codex", "models"))
        rows.append(("effort:agy", "models"))
        rows.append(("gateway:api", "gateway"))
        rows.append(("gateway:model", "gateway"))
        rows.append(("gateway:smart", "gateway"))
        rows.append(("gateway:key", "gateway"))
        rows.append(("option:force", "run"))
        rows.append(("action", "run"))
        return rows

    def _ensure_focus(self, rows: list[tuple[str, str]]) -> int:
        ids = [row_id for row_id, _ in rows]
        if self.focus in ids:
            return ids.index(self.focus)
        self.focus = ids[0]
        return 0

    def _short_effort(self, value: str) -> str:
        short = {"low": "low", "medium": "med", "high": "high", "xhigh": "xh"}
        return short.get(value, value or "def")

    def _get_agent_note(self, agent: Agent) -> str:
        api = self.apis[agent]
        if api.is_gateway:
            models = self._get_gateway_models(api)
            if not models:
                if api in Api.get_gateways() and not self.state.key_states.get(api):
                    return "set api key"
                return "no models"
            everyday = self._get_gateway_label(self._get_gateway_value("model", api), api)
            smart = self._get_gateway_label(self._get_gateway_value("smart", api), api)
            return f"{everyday} / {smart}"
        if agent is Agent.CLAUDE:
            pair = self.pick.pair or self._get_saved_pair()
            name = pair.key if pair else (self._get_setting("model") or "custom")
            efforts = "/".join(self._short_effort(self._get_effort(family)) for family in self._get_families())
            return f"{name} · {efforts}"
        if agent is Agent.CODEX:
            return self._get_codex_effort() or "default"
        return self._get_agy_effort() or "default"

    def _format_cycle(self, text: str, is_picked: bool, is_focused: bool, is_dim: bool) -> str:
        if is_picked:
            color = "1;92" if is_focused else "92"
        elif is_dim:
            color = "90"
        elif is_focused:
            color = "1;97"
        else:
            color = "97"
        body = self._paint(text, color)
        if is_focused:
            return f"{self._paint('‹', '36')} {body} {self._paint('›', '36')}"
        return f"  {body}"

    def _format_effort(self, value: str, is_picked: bool, is_focused: bool, is_dim: bool, tag: str = "") -> str:
        parts: list[str] = []
        for effort in Effort:
            if effort.value == value:
                if is_picked:
                    color = "1;92"
                elif is_focused:
                    color = "1;36"
                elif is_dim:
                    color = "90"
                else:
                    color = "1;97"
                parts.append(self._paint(f"[{effort.value}]", color))
            else:
                parts.append(self._paint(effort.value, "90"))
        sep = self._paint(" · ", "90")
        line = sep.join(parts)
        if value and value not in {effort.value for effort in Effort}:
            line = f"{self._paint(value, '97')}  {self._paint('(custom)', '90')}"
        if tag:
            line = f"{line}  {self._paint(tag, '90')}"
        return f"  {line}"

    def _format_gateway_picker(self, is_focused: bool) -> str:
        parts: list[str] = []
        for api in Api.get_gateways():
            is_picked = self.pick.has_gateway(api)
            if api is self.gateway:
                if is_picked:
                    color = "1;92"
                elif is_focused:
                    color = "1;36"
                else:
                    color = "93" if api is Api.UNUSED else "96"
                parts.append(self._paint(f"[{api.title}]", color))
            else:
                parts.append(self._paint(api.title, "32" if is_picked else "90"))
        sep = self._paint(" · ", "90")
        line = sep.join(parts)
        if is_focused:
            return f"{self._paint('‹', '36')} {line} {self._paint('›', '36')}"
        return f"  {line}"

    def _format_key(self, is_focused: bool) -> str:
        api = self.gateway
        state = self.state.key_states.get(api, "")
        needs_key = any(self.apis[agent] is api for agent in self.selected)
        if state == "env":
            main = self._paint(f"from env ({api.env_key})", "92")
            hint = " · enter to also save file" if is_focused else ""
        elif state == "saved":
            main = self._paint("saved", "92")
            hint = " · enter update · del clear" if is_focused else ""
        elif state == "legacy":
            main = self._paint("from settings_unused.json", "92")
            hint = " · enter to save key" if is_focused else ""
        else:
            main = self._paint("not set", "93" if needs_key else "90")
            hint = " · enter to set" if is_focused else ""
        return f"  {main}{self._paint(hint, '90')}"

    def _format_actions(self, is_focused: bool) -> str:
        pending = self._count_pending()
        colors = {
            Mode.SETUP: "1;92",
            Mode.APPLY: "1;36",
            Mode.PREVIEW: "1;36",
            Mode.SAVE: "1;95",
            Mode.USAGE: "1;94",
        }
        items: list[str] = []
        for mode in self.actions:
            label = f"apply ({pending})" if mode is Mode.APPLY and pending > 0 else mode.value
            if mode is self.action:
                text = f"[{label}]"
                items.append(self._paint(text, colors[mode]))
            elif mode is Mode.APPLY and pending > 0:
                items.append(self._paint(label, "32"))
            else:
                items.append(self._paint(label, "90"))
        body = "   ".join(items)
        if is_focused:
            return f"{self._paint('‹', '36')} {body} {self._paint('›', '36')}"
        return f"  {body}"

    def _get_action_hint(self) -> str:
        pending = self._count_pending()
        if self.action is Mode.SETUP:
            if self.is_forced:
                return "full setup with --force (overwrites differing files & settings)"
            return "install & sync tools, plugins, hooks, settings, and api"
        if self.action is Mode.APPLY:
            if pending:
                noun = "change" if pending == 1 else "changes"
                return f"fast update for {pending} pending {noun} (models, effort, api only)"
            return "fast update for models, effort, and api only (change a setting first)"
        if self.action is Mode.PREVIEW:
            return "dry run of full setup — shows what would change, writes nothing"
        if self.action is Mode.SAVE:
            return "copy your current live setup and settings back into kit/"
        return "show recent context, token totals, and rate limits"

    def _get_footer_hint(self) -> str:
        if self.focus.startswith("agent:"):
            return "↑/↓ move · space pick · ←/→ api · tab section · enter run · q quit"
        if self.focus == "gateway:key":
            return "↑/↓ move · enter set key · del clear · tab section · q quit"
        if self.focus == "action":
            return "↑/↓ move · ←/→ action · enter run · r reload · q quit"
        return "↑/↓ move · ←/→ change · space next · tab section · enter run · q quit"

    def _build_lines(self) -> list[str]:
        rows = self._get_rows()
        self._ensure_focus(rows)
        title = f"{self._paint('>_', '36')} {self._paint('agent-setup', '1;97')}  {self._paint('·', '90')}  Claude, Codex, and agy"
        width = 62
        pad = max(0, width - 4 - 41)
        lines = [
            self._paint(f"╭{'─' * width}╮", "90"),
            f"{self._paint('│', '90')}  {title}{' ' * pad}  {self._paint('│', '90')}",
            self._paint(f"╰{'─' * width}╯", "90"),
            "",
            f"  {self._paint('agents', '90')}",
        ]
        for agent in self.agents:
            row_id = f"agent:{agent.key}"
            is_focused = self.focus == row_id
            cursor = self._paint("›", "36") if is_focused else " "
            is_on = agent in self.selected
            check = self._paint("[●]", "92") if is_on else self._paint("[ ]", "90")
            key = self._paint(f"{agent.key:<6}", "1;97" if is_focused else ("97" if is_on else "90"))
            is_found = self.state.installed.get(agent, False)
            tag = self._paint("installed", "32") if is_found else self._paint("missing  ", "93" if is_on else "90")
            api = self.apis[agent]
            is_api_changed = api != self.state.apis.get(agent, Api.OWN)
            if is_api_changed:
                api_color = "1;92"
            elif api is Api.UNUSED:
                api_color = "93"
            elif api is Api.EXP:
                api_color = "96"
            else:
                api_color = "97" if is_focused else "90"
            pad_api = " " * (6 - len(api.key))
            if is_focused:
                api_part = f"{self._paint('‹', '36')} {self._paint(api.key, api_color)} {self._paint('›', '36')}{pad_api}"
            else:
                api_part = f"  {self._paint(api.key, api_color)}  {pad_api}"
            note = self._get_agent_note(agent)
            if len(note) > 23:
                note = f"{note[:22]}…"
            if api is Api.UNUSED and is_on:
                note_color = "33"
            elif api is Api.EXP and is_on:
                note_color = "36"
            else:
                note_color = "90"
            lines.append(f"  {cursor} {check} {key}  {tag}  {api_part}  {self._paint(note, note_color)}")

        lines.append("")
        lines.append(f"  {self._paint('models & effort', '90')}")

        claude_dim = Agent.CLAUDE not in self.selected
        claude_tag = "(own)" if self.apis[Agent.CLAUDE].is_gateway else ""
        pair = self.pick.pair or self._get_saved_pair()
        if pair:
            pair_title = pair.title
        else:
            advisor = self._get_setting("advisorModel") or "no"
            pair_title = f"yours: {self._get_setting('model') or 'default'}, {advisor} advisor"
        lines.append(
            self._row(
                "pair",
                "claude models",
                self._format_cycle(pair_title, self.pick.pair is not None, self.focus == "pair", claude_dim)
                + (f"  {self._paint(claude_tag, '90')}" if claude_tag else ""),
                self.pick.pair is not None,
                claude_dim,
            )
        )
        for family in self._get_families():
            row_id = f"effort:{family.key}"
            lines.append(
                self._row(
                    row_id,
                    f"{family.key} effort",
                    self._format_effort(
                        self._get_effort(family),
                        family in self.pick.efforts,
                        self.focus == row_id,
                        claude_dim,
                        claude_tag,
                    ),
                    family in self.pick.efforts,
                    claude_dim,
                )
            )
        codex_dim = Agent.CODEX not in self.selected
        codex_tag = "(own)" if self.apis[Agent.CODEX].is_gateway else ""
        lines.append(
            self._row(
                "effort:codex",
                "codex effort",
                self._format_effort(
                    self._get_codex_effort(),
                    self.pick.codex_effort is not None,
                    self.focus == "effort:codex",
                    codex_dim,
                    codex_tag,
                ),
                self.pick.codex_effort is not None,
                codex_dim,
            )
        )
        agy_dim = Agent.AGY not in self.selected
        agy_tag = "(own)" if self.apis[Agent.AGY].is_gateway else ""
        lines.append(
            self._row(
                "effort:agy",
                "agy effort",
                self._format_effort(
                    self._get_agy_effort(),
                    self.pick.agy_effort is not None,
                    self.focus == "effort:agy",
                    agy_dim,
                    agy_tag,
                ),
                self.pick.agy_effort is not None,
                agy_dim,
            )
        )

        lines.append("")
        lines.append(f"  {self._paint('gateways', '90')}")
        lines.append(
            self._row(
                "gateway:api",
                "provider",
                self._format_gateway_picker(self.focus == "gateway:api"),
                self.pick.has_gateway(self.gateway),
                False,
            )
        )
        everyday = self._get_gateway_label(self._get_gateway_value("model"))
        smart = self._get_gateway_label(self._get_gateway_value("smart"))
        has_model = self.gateway in self.pick.gateway_models
        has_smart = self.gateway in self.pick.gateway_smarts
        lines.append(
            self._row(
                "gateway:model",
                "everyday model",
                self._format_cycle(everyday, has_model, self.focus == "gateway:model", False),
                has_model,
                False,
            )
        )
        lines.append(
            self._row(
                "gateway:smart",
                "smart model",
                self._format_cycle(smart, has_smart, self.focus == "gateway:smart", False),
                has_smart,
                False,
            )
        )
        lines.append(
            self._row(
                "gateway:key",
                "api key",
                self._format_key(self.focus == "gateway:key"),
                False,
                False,
            )
        )

        lines.append("")
        force_val = self._paint("on", "1;93") if self.is_forced else self._paint("off", "90")
        force_note = self._paint(
            "(overwrite differing files & settings)" if self.is_forced else "(keep your own files & settings)",
            "90",
        )
        force_text = (
            f"{self._paint('‹', '36')} {force_val} {self._paint('›', '36')}  {force_note}"
            if self.focus == "option:force"
            else f"  {force_val}   {force_note}"
        )
        lines.append(self._row("option:force", "force", force_text, self.is_forced, False))
        lines.append(self._row("action", "run", self._format_actions(self.focus == "action"), False, False))

        used_gateways = [
            api.title for api in Api.get_gateways() if any(self.apis[agent] is api for agent in self.selected)
        ]
        if used_gateways:
            names = " and ".join(used_gateways)
            verb = "are third parties — they" if len(used_gateways) > 1 else "is a third party — it"
            lines.append(f"  {self._paint(f'! {names} {verb} can read prompts and code', '93')}")
        lines.append(f"  {self._paint(self._get_action_hint(), '90')}")
        if self.notice:
            lines.append(f"  {self._paint(self.notice, self.notice_color)}")
        else:
            lines.append(f"  {self._paint(self._get_footer_hint(), '90')}")
        return lines

    def _row(self, row_id: str, label: str, value: str, is_marked: bool, is_dim: bool) -> str:
        is_focused = self.focus == row_id
        cursor = self._paint("›", "36") if is_focused else (self._paint("•", "92") if is_marked else " ")
        label_color = "1;97" if is_focused else "90"
        return f"  {cursor} {self._paint(f'{label:<15}', label_color)}{value}"

    def _render(self) -> None:
        lines = self._build_lines()
        if self.has_color:
            sys.stdout.write("\033[H")
            for line in lines:
                sys.stdout.write(f"\033[2K{line}\n")
            sys.stdout.write("\033[J")
        else:
            sys.stdout.write("\n".join(lines) + "\n")
        sys.stdout.flush()

    def _clear_screen(self) -> None:
        if self.has_color:
            sys.stdout.write("\033[2J\033[H")
            sys.stdout.flush()

    def _read_key(self) -> str:
        key = msvcrt.getwch()
        if key in ("\x00", "\xe0"):
            code = msvcrt.getwch()
            mapping = {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT", "S": "DELETE"}
            return mapping.get(code, "")
        return key

    def _edit_key(self) -> None:
        api = self.gateway
        sys.stdout.write("\033[?25h")
        sys.stdout.write(f"\n  {self._paint(f'{api.title} api key', '1;97')} {self._paint('(enter save · esc cancel)', '90')}: ")
        sys.stdout.flush()
        chars: list[str] = []
        try:
            while True:
                key = msvcrt.getwch()
                if key in ("\x00", "\xe0"):
                    msvcrt.getwch()
                    continue
                if key in ("\x1b", "\x03"):
                    self.notice = "api key unchanged"
                    self.notice_color = "90"
                    return
                if key in ("\r", "\n"):
                    break
                if key == "\x08":
                    if chars:
                        chars.pop()
                        sys.stdout.write("\b \b")
                        sys.stdout.flush()
                    continue
                if key.isprintable():
                    chars.append(key)
                    sys.stdout.write("*")
                    sys.stdout.flush()
        finally:
            sys.stdout.write("\033[?25l")
            sys.stdout.flush()
        value = "".join(chars).strip()
        if not value:
            self.notice = "api key unchanged"
            self.notice_color = "90"
            return
        save_gateway_key(self.state.home, api, value)
        self.state.key_states[api] = get_key_state(self.state.home, api, api.get_url())
        self.state.gateways[api] = load_gateway_state(self.state.home, self.state.kit_dir, api)
        loaded = {model_id for model_id, _ in self._get_gateway_models(api)}
        if self.pick.gateway_models.get(api) not in loaded:
            self.pick.gateway_models.pop(api, None)
        if self.pick.gateway_smarts.get(api) not in loaded:
            self.pick.gateway_smarts.pop(api, None)
        self._sync_default_action()
        if loaded:
            noun = "model" if len(loaded) == 1 else "models"
            self.notice = f"api key saved · loaded {len(loaded)} {api.title} {noun}"
            self.notice_color = "92"
        else:
            self.notice = f"api key saved to ~/.agent-setup/{api.key_file} · could not load models"
            self.notice_color = "93"

    def _change_focused(self, delta: int) -> None:
        if self.focus.startswith("agent:"):
            agent = next(item for item in self.agents if f"agent:{item.key}" == self.focus)
            self._step_api(agent, delta)
        elif self.focus == "pair":
            self._step_pair(delta)
        elif self.focus.startswith("effort:"):
            name = self.focus.split(":", 1)[1]
            if name == "codex":
                self._step_codex(delta)
            elif name == "agy":
                self._step_agy(delta)
            else:
                family = next(item for item in Family if item.key == name)
                self._step_family(family, delta)
        elif self.focus == "gateway:api":
            self._step_gateway_api(delta)
        elif self.focus == "gateway:model":
            self._step_gateway("model", delta)
        elif self.focus == "gateway:smart":
            self._step_gateway("smart", delta)
        elif self.focus == "option:force":
            self.is_forced = not self.is_forced
            self._sync_default_action()
        elif self.focus == "action":
            position = (self.actions.index(self.action) + delta) % len(self.actions)
            self.action = self.actions[position]
            self.is_action_pinned = True

    def _toggle_agent(self, agent: Agent) -> None:
        if agent in self.selected:
            self.selected.remove(agent)
        else:
            self.selected.add(agent)
        self._sync_default_action()

    def _jump_section(self, rows: list[tuple[str, str]]) -> None:
        index = self._ensure_focus(rows)
        current = rows[index][1]
        order = list(dict.fromkeys(section for _, section in rows))
        wanted = order[(order.index(current) + 1) % len(order)]
        self.focus = next(row_id for row_id, section in rows if section == wanted)

    def _build_choice(self) -> tuple[tuple[Agent, ...], Mode, bool, Pick, dict[Agent, Api]] | None:
        if not self.selected:
            self.notice = "pick at least one agent"
            self.notice_color = "91"
            return None
        if self.action is Mode.APPLY and self._count_pending() == 0:
            self.notice = "no pending changes — edit a setting or pick setup"
            self.notice_color = "93"
            return None
        chosen = tuple(agent for agent in self.agents if agent in self.selected)
        has_claude = Agent.CLAUDE in self.selected
        pair = self.pick.pair if has_claude else None
        efforts: dict[Family, Effort] = {}
        if has_claude:
            shown = self._get_families()
            efforts = {family: effort for family, effort in self.pick.efforts.items() if family in shown}
        codex_effort = self.pick.codex_effort if Agent.CODEX in self.selected else None
        agy_effort = self.pick.agy_effort if Agent.AGY in self.selected else None
        pick = Pick(
            pair=pair,
            efforts=efforts,
            codex_effort=codex_effort,
            agy_effort=agy_effort,
            gateway_models=dict(self.pick.gateway_models),
            gateway_smarts=dict(self.pick.gateway_smarts),
        )
        apis = {agent: self.apis[agent] for agent in chosen}
        is_forced = self.is_forced if self.action in (Mode.SETUP, Mode.PREVIEW) else False
        return chosen, self.action, is_forced, pick, apis

    def choose(self) -> tuple[tuple[Agent, ...], Mode, bool, Pick, dict[Agent, Api]] | str | None:
        self._clear_screen()
        sys.stdout.write("\033[?25l")
        sys.stdout.flush()
        try:
            while True:
                rows = self._get_rows()
                index = self._ensure_focus(rows)
                self._render()
                key = self._read_key()
                self.notice = ""
                if key in ("UP", "k"):
                    self.focus = rows[(index - 1) % len(rows)][0]
                elif key in ("DOWN", "j"):
                    self.focus = rows[(index + 1) % len(rows)][0]
                elif key == "\t":
                    self._jump_section(rows)
                elif key in ("LEFT", "h"):
                    self._change_focused(-1)
                elif key in ("RIGHT", "l"):
                    self._change_focused(1)
                elif key == " ":
                    if self.focus.startswith("agent:"):
                        agent = next(item for item in self.agents if f"agent:{item.key}" == self.focus)
                        self._toggle_agent(agent)
                    elif self.focus == "gateway:key":
                        self._edit_key()
                    elif self.focus == "action":
                        choice = self._build_choice()
                        if choice is not None:
                            return choice
                    else:
                        self._change_focused(1)
                elif key in ("DELETE", "\x08") and self.focus == "gateway:key":
                    api = self.gateway
                    if clear_gateway_key(self.state.home, api):
                        self.state.key_states[api] = get_key_state(self.state.home, api, api.get_url())
                        self.notice = f"saved {api.title} api key removed"
                        self.notice_color = "93"
                    else:
                        self.notice = f"no saved {api.title} api key file to remove"
                        self.notice_color = "90"
                elif key in ("1", "2", "3"):
                    self._toggle_agent(self.agents[int(key) - 1])
                elif key in ("a", "A"):
                    if len(self.selected) == len(self.agents):
                        self.selected.clear()
                    else:
                        self.selected = set(self.agents)
                    self._sync_default_action()
                elif key in ("u", "U"):
                    if self.focus.startswith("agent:"):
                        agent = next(item for item in self.agents if f"agent:{item.key}" == self.focus)
                        self._step_api(agent, 1)
                    else:
                        self._step_all_apis()
                elif key in ("m", "M"):
                    self._step_pair(1)
                elif key in ("c", "C"):
                    self._step_codex(1)
                elif key in ("g", "G"):
                    self._step_agy(1)
                elif family := next((item for item in self._get_families() if item.button == key.lower()), None):
                    self._step_family(family, 1)
                elif key in ("f", "F"):
                    self.is_forced = not self.is_forced
                    self._sync_default_action()
                elif key in ("p", "P"):
                    self.action = Mode.SETUP if self.action is Mode.PREVIEW else Mode.PREVIEW
                    self.is_action_pinned = True
                elif key in ("r", "R"):
                    return "reload"
                elif key in ("\r", "\n"):
                    if self.focus == "gateway:key":
                        self._edit_key()
                        continue
                    choice = self._build_choice()
                    if choice is not None:
                        return choice
                elif key in ("q", "Q", "\x1b", "\x03"):
                    self._clear_screen()
                    return None
        finally:
            sys.stdout.write("\033[?25h")
            sys.stdout.flush()
