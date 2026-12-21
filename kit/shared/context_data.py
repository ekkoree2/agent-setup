def get_style(langs: list[str] | None = None) -> str:
    head = """Code style: write like ekkoree unless repo differs. Full ref only if unsure: `C:/Users/Admin/.claude/style-guide.md`.
Shell: run Python with `py`, never `python`/`python3`. Replies: short, plain, direct; keep edge cases, caveats, and real checks.

Karpathy coding principles (always on)
- Think first: state assumptions, ask when unsure, flag tradeoffs.
- Keep it simple: smallest change; no extra layers, unused flags, or speculative code.
- Surgical edits: touch only needed files/lines; match local style; clean only what you break.
- Check the goal: run concrete checks/tests before finishing.

Hard rules
- No comments ever (`//`, `#`, `/* */`, banners, docstrings) except JS JSDoc type tags and existing Java author headers. Never remove existing comments.
- Types are docs (Python hints, JS JSDoc tags only). Don't repeat code; share helpers.
- Plain A1-A2 short names (`bot`, `target`, `amount`, `big`, `get`, `check`, `extra`, `cost`, `shake`, `space`); no `processedResultData`/`utilityManager`.
- No constants (inline values); data/behaviour in enum or base + `impl/`. Never `handle*`/`process*`; callbacks `on<Thing>`."""

    by_lang: dict[str, str] = {
        "python": """Python
- `snake_case`, `PascalCase`, `UPPER_SNAKE` enums; internal `_name`, params never `_`. Full hints (`-> None`, `str | None`, `list[str]`).
- Prefixes: `get_`, `check_`, `is_`/`has_`/`should_`, `load_`/`save_`, bare action verbs.
- Tuple enums, `@dataclass`, tiny custom errors, double quotes, f-strings, asyncio, short lowercase errors.
- Layout: `main.py` + `src/` (`console/`, `network/`, `storage/`, `models.py`, `utils.py`, `exceptions.py`, `modules/base.py` + `impl/`).""",
        "js": """JS / TS
- JSDoc type tags only on custom items; `camelCase`, `PascalCase`, `is`/`has`/`can` bools, plural collections; `const` > `let`, no `var`.
- Semicolons, 4 spaces, double quotes; Node=CJS, browser=ESM, entry `index.js`.""",
        "go": """Go
- No comments; short locals, 1-2 char receivers; check `err != nil`, `<Thing>Error` structs; `main.go` + role files, `New<Thing>`/`With<Thing>`, `go func` + WaitGroup/Mutex, gofmt.""",
        "java": """Java
- Lombok; explicit single imports (no wildcards/FQNs); suffixes `Service`/`Listener`/`Command`/`Model`/`Util`/`Helper`/`GUI`+`Panel`/`Pit*Event` (no suffix on domain, no `Manager`/`Handler`).
- Abstract base + `impl/` variants; abstract classes over interfaces; bare fluent builders (`.name(...)`); logs `&c&lFATAL!&7`/`&e&lINFO!&7`/`&a&lFINE!&7`.""",
    }

    wiki = "Wiki: `C:/Users/Admin/brain` (only if project context missing): `wiki/hot.md` -> `wiki/index.md` -> sub-index -> pages."

    picked = [text for key, text in by_lang.items() if langs and key in langs]
    if langs is None:
        picked = list(by_lang.values())
    return "\n\n".join([head, *picked, wiki])


STYLE = get_style()

MEMORY = """agent-setup notes
- Hooks/mods, not rule files: Claude `kit/claude/mods/*`, agy `agent-rules`, Codex `hooks.json`, shared `kit/shared`. Setup deletes kit rule files.
- Limits scale with fill: full <=20%, small >=80%, linear between.
- Codex hooks can't rewrite cmd output without auto-approving; new hooks need `trusted_hash` in `config.toml` (setup never writes it).
- agy Stop hook `{"decision":"continue","reason":...}`: guard `continuationActive`, act only on `NO_TOOL_CALL`.
- Slash cmds from hooks: `kit/shared/keys.py` types them (Ctrl+J = newline); never type/open windows in GUI (`gui.py`: `codex app-server`, `agy acp`, `claude` stream-json).
- Gateways (`unused`, `exp`): `/unused`, `/exp`, `$unused`, `$exp` -> `main.py switch`. Models cached in `~/.agent-setup/run/<api>-models.json` (`<api>-prefs.json` overrides). `effort-keep` saves gateway effort in `modelSettings` (`max`->`xhigh`). `turn_off` blanks `ANTHROPIC_BASE_URL`/`ANTHROPIC_DEFAULT_*_MODEL`. Codex gateway: `apply_patch_tool_type=null`, web/agents/MCP off, `[mcp_servers.codex_tui]` disabled, restart after switch. agy: `~/.agent-setup/bin/agy.cmd --api`, GUI uses `--cli_dir_name <api>-gui`. unused.market blocks default urllib UA (403); `/v1` only.
- fresh-start/compact: judge rewrites 8-4000 char prompts via `karpathy.txt` (`+` skips; Codex gateway skips mid-chat `additionalContext` to protect `/v1/responses` cache). New-task clear: 35k+ (100k+ on `unused.market`); cheap judge (`haiku`/`gpt-6-luna`/`gemini-4-hydrogen-low` or gateway `judge`). agy compacts at 180k (`AGY_CLI_AUTO_COMPACT_OVERRIDE=180K`), Codex at 120k; post-compact recall in `recall.py`.
- `advisor` subagent: `opus`/`gpt-6.2-astra`/`pro`; secrets blocked by `permissions.deny` (Claude) and `read_dedup.py` (agy). Helpers use `CREATE_NO_WINDOW`.
- OpenIDEA hides blocked Codex prompts -> `gui.get_codex_block`; Claude `gui-note` prints notes.
- Tests: throwaway home + fake gateway, never real key; patch registry PATH; delete test chats by id."""
