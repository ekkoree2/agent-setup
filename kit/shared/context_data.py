def get_style(langs: list[str] | None = None) -> str:
    head = """Code style (all projects)

Write code like ekkoree. Match the repo if it clearly does something else.
Full naming/structure reference (read only when unsure): `C:/Users/Admin/.claude/style-guide.md`.

Shell: run Python with `py`, never `python` or `python3` (here they are the Windows Store stub and fail).
Replies: short, plain, direct. Cut filler, intros, and restating the prompt; never drop edge cases, caveats, or real checks.

Hard rules
- No comments ever. No `//`, `#`, `/* */`, banners, commented-out code, docstrings, Go doc comments. Only exceptions: JS JSDoc type tags, Java author header in repos that already use it.
- Never remove existing comments.
- Types are the docs: Python type hints, JS JSDoc tags (no prose).
- Don't repeat code: reuse existing methods; shared logic goes in a util/helper file.
- Names short, clear, human: `bot`, `target`, `victim`, `amount`, `lastAttack`, `spawnY`. No `processedResultData`, `utilityManager`.
- Plain A1-A2 English words: `big` not `large`, `get` not `obtain`, `check` not `verify`, `extra` not `margin`, `cost` not `penalty`, `shake` not `jitter`, `space` not `clearance`. Gamer slang ok. Longer plain beats short clever.
- No constants: write values inline. Data/behaviour goes in an enum or parent class + `impl/`.
- Never `handle*` / `process*`; callbacks are `on<Thing>`."""

    by_lang: dict[str, str] = {
        "python": """Python
- `snake_case`, `PascalCase` classes, `UPPER_SNAKE` enum members; internal `_name`, params never `_`.
- Type hints everywhere (`-> None` too, fields, unclear locals), modern syntax `str | None`, `list[str]`.
- Prefixes: `get_`, `check_`, `is_`/`has_`/`should_`, `load_`/`save_`, bare verbs for actions.
- Enums with tuple values, `@dataclass` shapes, tiny custom errors. Double quotes, f-strings, asyncio. Lowercase short error/log text.
- Layout: `main.py` + `src/` (`console/`, `network/`, `storage/`, `models.py`, `utils.py`, `exceptions.py`, `modules/base.py` + `modules/impl/`).""",
        "js": """JS / TS
- JSDoc tags only on everything custom (`@param`, `@returns`, `@type`, `@typedef`/`@property`).
- `camelCase`, `PascalCase` classes, booleans `is`/`has`/`can`, plural collections. `const` > `let`, never `var`.
- Semicolons, 4 spaces, double quotes. Node = CommonJS, browser = ES modules, entry `index.js`.""",
        "go": """Go
- No comments. Short locals and 1-2 letter receivers. `if err != nil` after every call; errors `<Thing>Error` structs.
- `main.go` + role files. `New<Thing>` / `With<Thing>`. `go func` + WaitGroup + Mutex. gofmt.""",
        "java": """Java
- Lombok for getters/setters/constructors. Explicit single-class imports, no wildcards, no FQNs.
- Suffixes: `Service` (registries/logic), `Listener`, `Command`, `Model` (state), `Util` (never `Utils`), `Helper`, `GUI`+`Panel`, `Pit*Event`. Domain classes no suffix. No `Manager`/`Handler` in new code.
- Abstract base in parent package, variants in `impl/`. Abstract classes over interfaces. Fluent builders use bare names (`.name(...)`).
- Log format: `&c&lFATAL!&7 <msg>`, `&e&lINFO!&7 <msg>`, `&a&lFINE!&7 <msg>`.""",
    }

    wiki = """Wiki
`C:/Users/Admin/brain` - only when project context is missing (not for general coding): read `wiki/hot.md`, then `wiki/index.md`, then domain sub-index, then pages."""

    picked = [text for key, text in by_lang.items() if langs and key in langs]
    if not picked:
        picked = list(by_lang.values())
    return "\n\n".join([head, *picked, wiki])


STYLE = get_style()

MEMORY = """agent-setup notes

Tools, not rules
- No rule files. New behaviour is a Claude mod (`kit/claude/mods/*`), an agy agent-rules hook, or a Codex `hooks.json` entry. Shared Python lives in `kit/shared`. Setup removes kit-made rule files and keeps files the user wrote.
- Limits scale with chat fill: full size up to 20% of the window, small size from 80%, straight line between.
- Codex hooks cannot rewrite a command's output unless they also auto-approve it.
- New Codex hooks need a `trusted_hash` in `config.toml`; setup never writes trust.
- agy has a real Stop hook: `{"decision":"continue","reason":...}` sends the model back. Guard it with `continuationActive` and act only on `terminationReason == NO_TOOL_CALL`.
- Hooks cannot run slash commands; `kit/shared/keys.py` types them into the console (Ctrl+J is a newline).

Gateways (unused.market & experientiallabs.ai)
- `/unused` and `/exp` in claude and agy, `$unused`/`$exp` (and `unused`/`exp on|off|status`) in codex; all run this repo's `main.py switch`. Defaults: GLM 5.3 (`unused`) / GLM 5.4 (`exp`) for everyday work, Kimi K3.1 Pro for hard thinking. Keys: `UNUSED_API_KEY`/`unused.key` and `EXPLABS_API_KEY`/`exp.key`.
- The `effort-keep` mod saves an effort picked on a gateway into `modelSettings` in settings.json, so one pick lasts every session and `/unused` or `/exp` cycles. A `max` pick is saved as `xhigh`: settings.json cannot hold `max`, it is session-only. Own login, `opusplan` mode and subagents are left alone.
- `turn_off` writes `""` for `ANTHROPIC_BASE_URL` and `ANTHROPIC_DEFAULT_*_MODEL` in settings env on purpose: a running claude keeps removed keys and would send its OAuth token to the gateway. Shell `ANTHROPIC_API_KEY`/`AUTH_TOKEN` also stay `""`.
- Codex on a gateway needs `apply_patch_tool_type` null, web search/agents/MCP off, the disabled `[mcp_servers.codex_tui]` entry, and Kimi only as `review_model`. Restart Codex after a switch.
- agy's wrapper `~/.agent-setup/bin/agy.cmd` is the state (`--api unused|exp`); the local bridge maps `gemini-*` ids to `unused-<id>` or `exp-<id>` models and hides `UNUSED_API_KEY` and `EXPLABS_API_KEY` from the chat.
- unused.market blocks the default urllib User-Agent (403) and its web pages refuse fetches; only the `/v1` API works.

fresh-start and compaction
- The same judge rewrites eligible 15-2000 character coding prompts with `kit/shared/karpathy.txt` (goal, scope, check). Claude replaces the text. Codex and agy resubmit it in interactive terminals or pass it alongside the original in GUIs. A leading `+` skips both jobs.
- At 35k+ chat a cheap judge (haiku / `gpt-6-luna` low / `gemini-4-hydrogen-low`) reads each new prompt of 15+ chars, with the `[agent-setup judge]` sentinel against recursion. On `new`: claude clears in-window, agy gets `/clear` typed then the prompt, codex opens a new window (`cmd /c start`, breakaway). Judge failure keeps the chat. On a gateway the judge is the config's `judge` model: codex/agy run `unused/main.py judge`, claude reads `AGENT_SETUP_JUDGE_MODEL`.
- agy compacts itself when `AGY_CLI_AUTO_COMPACT_OVERRIDE=120K` is in the env before the terminal opens; otherwise the hook nudges `/compact` at 120k/150k. Codex auto-compacts at 120k.
- agy's summary keeps only the last 10 requests, so `compact_memory.py` adds one system step after each compact: every user request, changed and most-read files, last commands, last 2 replies, and the log path. Codex keeps requests itself, so its SessionStart hook adds only the work part (`kit/shared/recall.py`, shared with agy).
- Hooks start helpers with `CREATE_NO_WINDOW` (a console popup steals a fullscreen game's focus). Setup patches Token Optimizer's `antigravity_doctor.py` the same way.

GUI apps (OpenIDEA, VS Code, desktop)
- They run `codex app-server`, `agy acp` and `claude` with stream-json on the same settings. `kit/shared/gui.py` tells them apart by the parent process and its arguments. Never type keys or open windows there.
- OpenIDEA hides blocked codex prompts, so `gui.get_codex_block` has the model read the note out. In claude the `gui-note` mod prints notes there: a mod's own hooks don't hear its own `$.command.run`.
- In a GUI agy ignores `--settings` and `--model`, so the launcher uses `--cli_dir_name <api>-gui` with its own settings.json.

Tests
- Throwaway home + fake gateway, never the real key. Patch out registry PATH writes. Delete test chats by exact id. Re-test live after a CLI update."""
