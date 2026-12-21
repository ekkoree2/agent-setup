# agent-setup

Set up and optimize **Claude Code**, **Codex CLI**, and **Antigravity (`agy`)** on Windows — together or individually, with no pre-set personal coding style rules.

## Quick start

Close running CLIs and double-click `setup.bat`. Python is installed for you if it's missing, then `setup` runs for all three tools right away. Press `enter` when it finishes, then start the CLIs again.

For extra options, press `m` when setup finishes or run `setup.bat menu` (`python main.py menu`):

- Navigate all rows with `↑/↓` (or `Tab` to jump sections) and change values with `←/→` or `Space`
- Toggle `claude`, `codex`, and `agy` individually and flip each between `own` login, [unused.market](#gateways), and [experientiallabs.ai](#gateways) right on the agent row
- Pick Claude models, Sonnet/Opus/Codex/agy effort, gateway everyday/smart models, and set or clear your `unused.market` or `experientiallabs.ai` API key inline
- Run `setup` (full install/sync, also repairs Token Optimizer's Codex launcher), `apply` (instant config/API-only update), `preview` (with one-key `apply` or `apply with force` right from the result), `save` (copy live setup into `kit/`), or `usage` (recent tokens & rate limits) — all without reopening
- Letter shortcuts still work from anywhere: `1`/`2`/`3` pick agents, `a` all, `u` api, `m`/`e`/`o`/`c`/`g` models & effort, `p` preview, `f` force, `r` reload, `q` quit

| path | what's in it |
|---|---|
| `setup.bat` | the one file to click; also takes any CLI flags below |
| `main.py`, `src/` | the setup program |
| `kit/` | what gets installed: settings, mods, hooks, agents |
| `tests/` | `py -B -m unittest discover -s tests` |

## CLI usage

```bat
python main.py menu
python main.py preview
python main.py setup --only codex
python main.py apply --only codex --codex-effort high
python main.py setup --only claude,agy --yes
python main.py setup --force --yes
python main.py setup --only claude --models sonnet --opus-effort high
python main.py switch --only claude --api unused
python main.py switch --only claude --api exp
python main.py usage
```

Flags:
- `setup | apply | preview | save | switch | usage | menu`: mode to run (`setup` by default). `menu` opens the interactive settings menu; `apply` fast-updates only picked models, effort, and api; `switch` only changes the api and needs `--api`; `usage` shows recent tokens and rate limits
- `--only`, `-a`: comma-separated list from `claude,codex,agy`
- `--force`: overwrite differing files, rules, and kept settings
- `--yes`, `-y`: skip the interactive picker and run immediately
- `--api`: `own`, `unused`, `exp`, or `web` (agy only), see [Gateways](#gateways)
- `--models`: Claude model pair, see below
- `--sonnet-effort`, `--opus-effort`, `--codex-effort`, `--agy-effort`: `low`, `medium`, `high` or `xhigh`
- `--unused-model`, `--unused-smart`, `--exp-model`, `--exp-smart`: gateway everyday and hard-thinking model ids

## Claude models

| `--models` | main model | advisor |
|---|---|---|
| `sonnet` (kit default) | Sonnet (`medium`) | read-only `advisor` agent (`opus`, only on hard calls) |
| `sonnet-opus` | Sonnet | built-in Opus advisor (high token burn) |
| `opus` | Opus | off |

- What you pick is written even without `--force`. If you pick nothing, `setup` keeps your own models and effort
- With `--force` and no pick, the kit defaults (`medium` effort across Claude, Codex, and agy) replace yours
- `save` copies your pair and effort into `kit/`

## What gets installed

Each CLI only installs and configures what it needs:

| app | what runs |
|---|---|
| `claude` | Git + Node + Claude CLI (when missing), Token Optimizer plugin (block read-dedup, no noisy prompt hints) + status line, read-only `advisor` agent (`opus`), `CLAUDE_CODE_DISABLE_ADVISOR_TOOL` when built-in advisor is off, 5m prompt cache TTL for main chats and subagents, 14k Bash output cap (trimmed by `context-fit`), bundled & plugin skills hidden from prompt, `PowerShell` tool off (uses Git Bash), background prompt suggestions/recaps/precompute-compact off, `fresh-start` mod (35k), `context-fit` (with subagent reply budget) and `check-work` mods, `effort-keep` mod (an effort picked on a gateway is saved to settings.json and lasts every session), `gui-note` mod (shows chat notes in OpenIDEA), `context-inject` mod (shared style + always-on Karpathy principles + notes from `kit/shared/context_data.py` at every session start, plus post-compact work memory via `recall.py`; `CLAUDE.md` and project memory are removed, backed up), `permissions.deny` for `.env`/secrets reads, `autoCompactWindow` 120k, `token-live` mod (live token totals), [`/unused` and `/exp`](#gateways) mod |
| `codex` | Git + Codex CLI (when missing), Token Optimizer (hooks + v5 features + bash compression + status line with token totals), `explorer` (`gpt-6-luna`) & `advisor` (`gpt-6.2-astra`) subagents, `claude-context` SessionStart hook (shared style + always-on Karpathy principles + post-compact work memory), `fresh-start` prompt guard (35k/120k), `check-work` Stop hook, 1000-token tool output cap, subagents keep your model unless you pick one |
| `agy` | Git + agy CLI (when missing), `Gemini 4 Neon (Medium)` default (user-selectable effort), status line with token totals including compactions, `AGY_CLI_AUTO_COMPACT_OVERRIDE=180K`, Token Optimizer (Stop rollup only; noisy PreInvocation trimmed), `agent-rules` plugin (range-aware `read_dedup` with adaptive read size and `.env`/secrets read guard, Windows command compressor with adaptive output size, read-only `advisor` (`pro`) subagent, Flash/Flash-Lite routing for lookup/research subagents and scaled reply budget, `claude-context` with always-on Karpathy principles, `compact-memory` and `check-work` Stop hooks, lean `fresh-start-judge` agent, `fresh-start` guard 35k/180k that types `/clear` and `/compact` for you) |

`setup` writes no rule files, and it removes `~/.claude/CLAUDE.md` and every project's memory files (backed up first). The code style and agent-setup notes live in `kit/shared/context_data.py` and each tool gets them from a hook (see [Context and checks](#context-and-checks-built-into-the-tools)). Old `AGENTS.md` / `GEMINI.md` links or copies made by earlier versions are removed too; files you wrote yourself are kept.

### Karpathy prompt (always active)

Run `py -B main.py setup --yes` with the CLIs closed, then restart them. Karpathy coding discipline works in two layers across Claude Code, Codex, and agy:

1. **Always-on principles**: `kit/shared/context_data.py` injects the Karpathy coding rules (think first, keep it simple, surgical edits, check the goal) on every session start and after every compact in all three tools, so even bypassed (`+`), very long, or timed-out prompts still follow them.
2. **Automatic prompt rewrite**: the fresh-start hooks use [karpathy.txt](kit/shared/karpathy.txt) to rewrite coding requests into `Goal`, `Scope`, and `Check`. Edit [karpathy.txt](kit/shared/karpathy.txt) to tune the rewrite rules and run setup again.

| Agent | Helper on your own login | How the rewrite reaches the main agent |
|---|---|---|
| Claude Code | `haiku` | Replaces the submitted text directly, including after a fresh start |
| Codex | `gpt-6-luna` low | Blocks the original turn and resubmits the rewrite in the interactive Windows terminal |
| agy | `gemini-4-hydrogen-low` | Stops the original turn and resubmits the rewrite in the interactive Windows terminal |

On `unused` or `exp` gateways the helper uses the gateway's auto-picked cheapest judge model from `/v1/models` (or your `judge` override in `~/.agent-setup/switch/<api>-prefs.json`). On agy's `web` gateway it tries a configured `unused`/`exp` fallback judge first and otherwise uses Gemini Web `flash`. This keeps your main model selection. Eligible coding messages go to the helper even on the first turn (below 35k tokens only the new request is sent; at 35k+ the same call also checks for a new task).

Start a message with `+` to bypass the rewrite and fresh-start check (Claude strips the leading `+`; Codex and agy keep it in the message). Very short messages (under 8 characters), pure acknowledgements, slash commands, `$` commands, and gateway switch commands (`unused`/`exp`/`web`) skip the helper. `@file` mentions and code syntax like `list<str>` or `->` are rewritten and preserved. Messages over 4,000 characters skip rewriting (the always-on Karpathy principles still apply). The original goes through if the helper times out, declines, or returns a malformed rewrite.

The [Codex submit hook](https://github.com/openai/codex/blob/main/codex-rs/hooks/src/events/user_prompt_submit.rs) and [agy PreInvocation hook](https://antigravity.google/docs/hooks/) cannot edit an existing message. The original may remain in history. In a GUI, script or unreachable console, Codex receives the rewrite as the working request in additional context and agy gets a follow-up user message. No keys are sent there. In a terminal, wait for the rewrite before typing again. If resubmission stalls, resend the original with `+`.

### fresh-start in codex and agy

Like the Claude mod, on a chat of 35k tokens or more a cheap model judges each new prompt (`gpt-6-luna` low effort for codex, `gemini-4-hydrogen-low` for agy, `haiku` for claude) of at least 8 chars. It sees your last 5 asks and the last reply, and answers `new`, `same` or `unsure`. On a gateway all three use the gateway's `judge` model instead (low effort, 500 reply tokens), with the gateway key (or Gemini Web `flash` on `web`).

- On `new` in agy, the hook stops the turn and types `/clear` and then your prompt into the same window for you. `/resume` brings the old chat back
- On `new` in codex (or if agy's window can't be reached), a fresh chat opens in a new window, in the same folder, with that prompt already sent. The old chat stays for `resume`
- Hooks cannot run slash commands themselves. For agy, `kit/shared/keys.py` types them into agy's console (Windows console input, found through the hook's parent process). Multi-line prompts are typed with Ctrl+J. Start the prompt with `+` to keep the old chat
- If the judge fails or times out, the chat is kept. If the window cannot open (no folder, prompt over 12k chars), you get a short message to run `/new` yourself
- The combined check sends at most five requests of 400 characters each, the last 1,000 characters of the reply and up to 4,000 characters of the new prompt. Codex uses a stripped `gpt-6-luna` entry with search and unused tools off. agy uses the lean `fresh-start-judge` agent without tools, rules or skills. Gateways get one plain chat call without tools.
- Flags you started the old chat with (`--model`, `--effort`) are not carried over to the new window
- Codex auto-compacts at 120k tokens and gates new prompts at 120k
- agy compacts mid-turn at `AGY_CLI_AUTO_COMPACT_OVERRIDE=180K`. Setup upgrades the old `120K` default and keeps other custom limits. Larger contexts can reduce the number of summaries and increase cached input. Check the active limit with `/context`.
- Restart your terminal or editor after setup to pick up the new limit. Without the override, the hook warns once at 180k. At the limit the next regular prompt becomes `/compact <your prompt>` in a terminal.
- `setup` raises the hook timeout to 25s. Codex asks you to approve the changed hook on the next start

### Cache reuse and usage

`py main.py usage` reads the latest session with usage data per CLI. Cached % is cache reads divided by all input. New input includes cache writes. Thinking is part of output. The tools line ranks recorded text by character count. It counts repeated call IDs once and pairs agy results with calls in order.

Claude asks for 5m caching on main chats and subagents. On past chats 1h caching raised the cached share a little, but its writes cost more, so the total went up about 11% at API prices. Claude compacts at about 120k (`autoCompactWindow` is 153000 because Claude Code keeps about 33k free). A provider may ignore the TTL. Codex uses its built-in session cache key. The agy gateway keeps tool order and JSON keys stable and forwards reported cache hits. There are no keep-alive calls. Restart the CLIs after setup for a clean comparison.

### Live token totals

Each CLI shows the open chat's recorded usage, for example `5,468 total · 5,345 in (3,000 cached) · 123 out`. This matches how unused.market groups tokens in Analytics → Requests. The 3,000 cached tokens are already in the 5,345 input tokens, leaving 2,345 new input tokens.

- `claude`: the `token-live` mod, in the status line. It starts from the chat log and adds every model call, subagents too
- `agy`: its own status line, subagents too. `setup` keeps a status line you made yourself
- `codex`: one line after each turn. Codex subagents are excluded. The built-in bar's `used` excludes cached tokens

Compare the same requests when checking the gateway. Context shows how much fits in the current window. Chat totals count each recorded call, including repeated input. A gateway can estimate usage on interrupted requests or charge for calls missing from the chat log. Gemini Web estimates usage from text length.

### Context and checks built into the tools

The tools do the token saving and the checking themselves, so no rule file has to ask the model for it. Every limit scales with how full the chat is: full size up to 20% of the window, the small size from 80%, a straight line between.

| what | Claude (`context-fit` / `check-work` mods) | codex | agy (`agent-rules` hooks) |
|---|---|---|---|
| file reads | Default 120 lines / 4.8k chars down to 80 / 3.2k. Explicit limits get 400 / 7.5k down to 200 / 5k. Whole files get up to 100 extra lines and 2.2k extra chars. Use the next offset or `allow_large` for more. Unchanged ranges are skipped once. | - | Large files start with 3k down to 2.2k bytes including line numbers. A single line bound gets 4k down to 3.2k. Explicit StartLine + EndLine get 6k down to 4k. Small overflows stay whole. Reads skip an unchanged prefix of 40 or more lines in bounded requests. Fully repeated ranges of 40 or more lines get one warning and can be retried. |
| command output | 2.4k chars down to 1.5k for logs, plus 1.3k before trimming. Keeps the head, tail and selected diagnostics. Saves the full output. Failed commands stay whole. | Native 1000-token limit and Token Optimizer bash compression | 2.4k down to 1.5k, plus 1k before trimming. Failed commands get 6k plus 2k before trimming. Trimmed results include a full output path. |
| web pages | Raw WebFetch pages get 12k chars down to 6k, plus 1k before trimming. The preview keeps the source and both ends of the page. Full text goes to `claude-cmd-out` in the temp folder. A failed save keeps the complete result in chat. | - | - |
| secret reads | `permissions.deny` blocks reading `.env`, `**/.env`, `secrets/**`, `.secrets/**` | Not hook-enforceable (reads run via shell commands) | `read_dedup` hook denies reading `.env`, `**/.env`, `secrets/**`, `.secrets/**` |
| subagents | `haiku` for plain lookups, read-only `advisor` (`opus`), reply budget 3.5k down to 1.5k chars | your model, `explorer` (`gpt-6-luna`) & read-only `advisor` (`gpt-6.2-astra`) agents | `flash_lite` for lookups, `flash` for research, read-only `advisor` (`pro`), reply budget 3.5k down to 1.5k chars |
| thinking effort | `effort-keep` saves an effort picked on a gateway into settings.json, so one pick lasts every session and `/unused` or `/exp` cycles | `medium`, `medium` in plan mode | user-selectable effort |
| check-work | stops the model once if it changed code and ran no passing test, build or type check | same, through a `Stop` hook | one reminder per user turn for missing or failed checks, only after `NO_TOOL_CALL` |
| Claude rules and memory | `context-inject` SessionStart hook adds the shared style + always-on Karpathy principles + notes (`kit/shared/context_data.py`); project `CLAUDE.md` and `~/.claude/rules` still load natively | `SessionStart` hook adds the shared style + always-on Karpathy principles + notes, `~/.claude/rules`, project `CLAUDE.md` files Codex does not load itself, and your skills list; again after a compact | the same, added as a system step on the first call and again after each compact |
| after a compact | native summary plus `context-inject` adds changed and most-read files, last commands, last 2 replies, and where the full log is (`recall.py`) | Codex keeps your requests but drops the work, so the `SessionStart` hook adds changed files, last commands, last 2 replies, and where the full log is | agy's summary keeps only the last 10 requests, so `compact_memory` adds one system step: every user request, changed and most-read files, last commands, last 2 replies, and where the full log is |

- `check-work` finds the check on its own: the `package.json` test/typecheck/build script, `tsc`, `cargo check`, `go vet`, Maven, Gradle, `dotnet build`, `pytest` when the project uses pytest, `unittest discover -s tests` when `tests/` exists, else `py_compile` / `node --check` on the changed files (using `py -B` on Windows)
- It sends the model back only once per turn, so a check that also failed before the change cannot loop
- Tool-specific limits: Codex hooks cannot adaptively cap/block file reads or rewrite command output without also auto-approving it; Codex and agy cannot edit a submitted user prompt inline (they resubmit or inject context instead); Gemini Web (`web`) is agy-only; `effort-keep` is Claude-only
- Shared code lives in `kit/shared/budget.py` (chat size, scale, trim), `kit/shared/checks.py` (check-work for codex and agy), `kit/shared/recall.py` (compact memory for codex and agy), `kit/shared/context_data.py` (the style and notes themselves) and `kit/shared/claude_context.py` (injects them into all three tools)
- The context hook skips the fresh-start judge, so the cheap judge stays cheap
- Hooks start their helpers with no console window, so a fullscreen game keeps focus. The judges also skip agy's auto update. Token Optimizer's agy doctor opened a window after every agy turn, so `setup` patches it to run hidden too (a Token Optimizer update undoes it, run `setup` again)

## GUI apps

Everything `setup` installs also works when an app runs the tools for you instead of a terminal. The app and the terminal share the same settings, so you run `setup.bat` once.

| app | `claude` | `codex` | `agy` |
|---|---|---|---|
| [OpenIDEA](https://github.com/l0ng-ai/openidea) | chat notes show as a normal line | chat notes are read out by the model (OpenIDEA does not show hook messages) | chat notes show as a warning line |
| VS Code extensions | chat notes show as a warning | chat notes show as hook feedback | |
| Claude and Codex desktop apps | same as VS Code | same as VS Code | |

What is different from a terminal:
- **Claude in OpenIDEA** loads the built-in Agent and Skill tools through ToolSearch when available. Reads, commands, Grep and Glob share 5,000 characters per model step, dropping to 3,000 as the chat fills. The first code result can use up to about 7,500 characters, dropping to 5,000. Each later result still gets a preview. Failed commands keep their output.
- **When OpenIDEA results are shortened**, Claude gets a path to the full command output, an offset for more file lines or Grep paths, or a hint to narrow a Glob pattern. Even `allow_large` reads come in parts. Claude can request one long line in full with its offset, `limit: 1` and `allow_large: true`.
- **New task on a big chat**: nothing is typed or opened for you. You get a short note: start a new chat, or send the prompt again (or start it with `+`) to stay
- **Compaction** asks you to run `/compact` in the app at 120k for Codex or 180k for agy by default.
- **`unused on` / `exp on` / `off`** in codex and agy: start a new chat to move, open chats stay where they are. Restart the app if the model list looks old. The first `agy` switch needs an app restart so it finds the new `agy` on your PATH
- **agy on a gateway**: the app's own model list stays. Argon runs the hard-thinking model, everything else runs the everyday one

Good to know:
- Codex hooks must be approved once in a terminal (`codex`), the apps cannot ask. Until then `unused on` goes to the model as a normal message
- In OpenIDEA a codex note costs one short reply. If your own login is out of quota you see the limit error instead of the note, but the switch is already done: start a new chat
- This was checked by starting the tools the same way the apps do, not by clicking inside the apps

## Gateways

Claude Code, Codex and agy can run on [unused.market](https://unused.market/marketplace) (`unused`) or [experientiallabs.ai](https://platform.experientiallabs.ai/usage) (`exp`) instead of their own login. You still start them with `claude`, `codex` and `agy`.

Privacy: both gateways are third parties. They can read your prompts, your code, and tool output. Do not use them with secrets or private work.

### Switch any time

Run `setup.bat` once. After that, type this in the chat:

| what you want | `claude` | `codex` | `agy` |
|---|---|---|---|
| flip | `/unused` or `/exp` | | |
| use a gateway | `/unused on` or `/exp on` | `unused on` or `exp on` | `/unused on`, `/exp on`, `unused on`, or `exp on` |
| use your own login | `/unused off` or `/exp off` | `unused off` or `exp off` | `/unused off`, `/exp off`, `unused off`, or `exp off` |
| show which one | `/unused status` or `/exp status` | `unused` or `exp` | `/unused status`, `/exp status`, `unused`, or `exp` |
| after a switch | nothing, the window moves | nothing, the idle chat reopens with the same session | nothing, the idle chat reopens with the same session |
| after a switch in a GUI app | nothing, the window moves | start a new chat | start a new chat |

- Switching directly between `unused` and `exp` works too (for example, `/exp on` while on `unused.market`)
- Codex asks you to review new hooks on the first start after `setup`. Trust them, or `unused on` / `exp on` goes to the model as a normal message
- agy does not know a bare `/unused` or `/exp`, so add `on`, `off` or `status`
- The first time for agy, open a new terminal so it finds the new `agy` on your PATH
- The commands run this folder's `main.py`. If you move the folder, run `setup.bat` again

Claude Code:
- **Every open Claude window moves too**, including IDE extensions and desktop apps that use the same settings. Close windows with private work before `/unused on` or `/exp on`
- The next message sends the whole chat to the new side. Type `/clear` first if it holds anything private
- In other open windows, pick a model with `/model`, or their next message can fail

Codex and agy:
- An idle terminal chat exits and reopens with its session ID so it loads the new provider and model list. Busy chats are left alone; if the handoff cannot run, close and reopen the app yourself
- GUI chats are not restarted or sent keys. Start a new chat there
- Codex's picker is replaced with the gateway catalog. agy adds the gateway models, but its CLI still lists the built-in Google models too
- A chat you resume after `unused on` or `exp on` can be sent to the gateway, old messages included

### Models

Models are fetched live from each gateway's `/v1/models` endpoint when you switch, open the menu, or launch `agy` (cached in `~/.agent-setup/run/<api>-models.json` for offline fallback). Defaults auto-pick the latest everyday model (e.g. latest GLM), the latest hard-thinking model (e.g. latest Kimi Pro), and the latest cheap judge model (e.g. latest DeepSeek/GLM flash).

| tool | everyday model (latest auto-picked) | hard thinking model (latest auto-picked) |
|---|---|---|
| `claude` | implementation, quick tasks (`low` effort), Sonnet and Haiku helpers | ideas/planning/hard debugging, plan mode, Opus and Fable helpers, the `unused-advisor` agent |
| `codex` | everything else | `/review` |
| `agy` | main chat, `flash` helpers | `pro` helpers |

- Claude Code starts on the everyday model. Pick another model with `/model` or consult `unused-advisor` whenever you decide
- `unused-advisor` is a read-only agent that is only there while Claude Code is on a gateway. Claude can call it on hard choices, or you can ask for it
- Codex has no plan model and no helpers on a gateway, so the smart model only reviews. Pick another model with `/model` for a whole chat

### agy on Gemini Web

`web` runs agy on gemini.google.com with your own Google account instead of an API key. Only agy can use it.

- Type `/web` in agy, or run `agy web login`. It uses the browser you already have open (your default, if it is Chrome, Edge, Brave, Vivaldi or Chromium), so there is no new Google login: your browser restarts once with your tabs, and agy reads the `__Secure-1PSID` and `__Secure-1PSIDTS` cookies from your live session over the devtools protocol. Stay signed in to Google. `agy web login profile` uses a separate browser profile instead, and `agy web login paste` takes the two cookies by hand
- `agy web status | check | logout`, or `/web status`, `/web login`, `/web logout` in agy
- `gemini-*-pro` ids use Gemini Pro, others use Flash. If Pro is out of quota it moves to Thinking, then Flash, and remembers that for an hour (10 minutes if Google blocks the pc). Out-of-quota notes show up in the thinking text
- When every Gemini Web model is out, it uses your `unused.market` or `exp` key if you have one (`fallback` in `kit/shared/unused/web.json`), and goes back to Gemini Web when the hour is over. That sends the chat to that gateway
- Expired cookies are rotated by themselves. If that fails, it re-reads them from your browser if it is open, or from the separate profile, and after that you get `run: agy web login`
- Chats are temporary, so they stay out of your Gemini history. Images are not sent. Tools work by asking the model for a `tool_calls` block, so long agent chats can hit Gemini's prompt size limit
- This uses Gemini's private web protocol (based on [FreeGem](https://github.com/plokmklo/freegem), MIT), so Google can break it at any time

### All tools: picker or flags

In the picker, press `u` (or `←/→`) on a tool to cycle `own` -> `unused` -> `exp`, then press enter. Or use flags:

```bat
python main.py switch --api unused
python main.py switch --only codex --api exp
python main.py switch --only claude,agy --api own
```

- `switch` only changes the api. `setup` with `--api` does a full setup too
- Close Codex and agy first, and open them again after
- `--api own|unused|exp` applies to the tools in `--only` (all three without it)
- If you pick nothing in `setup`, each tool stays as it is
- Type `/model` inside the tool to pick another model. Switching or running `setup` again puts the defaults back
- Switching back restores your old values. A model and effort picked on each gateway are remembered separately: switching back starts on them instead of the default model
- If `setup` stops half way, tools can be left on your own login. Check the picker and run it again
- API keys:
  - `unused.market`: `UNUSED_API_KEY`, then `~/.agent-setup/unused.key`, then `~/.claude/settings_unused.json`
  - `experientiallabs.ai`: `EXPLABS_API_KEY`, then `~/.agent-setup/exp.key`
  - If none is set, `setup` asks for it and saves it to `unused.key` or `exp.key` as plain text (press enter to skip). Switching in a chat never asks. If you only use env vars, they must stay set while you use the tools. agy on a gateway hides both env vars from itself, so `unused on` / `exp on` typed there needs the `.key` file
- `save` never copies keys or gateway settings into `kit/`
- Models are fetched dynamically from `/v1/models` (cached at `~/.agent-setup/run/<api>-models.json`; no hardcoded `config.json` or `exp.json`). Pick everyday (`model`) and hard-thinking (`smart`) overrides in the menu or with `--unused-model`/`--unused-smart`/`--exp-model`/`--exp-smart` — overrides save to `~/.agent-setup/switch/<api>-prefs.json` (which also accepts `judge` and `claude_env`, like `{"CLAUDE_CODE_MAX_OUTPUT_TOKENS": "4096"}`). Override the gateway URL with `UNUSED_BASE_URL` or `EXPLABS_BASE_URL`

| tool | what is switched | off while on a gateway |
|---|---|---|
| `claude` | `~/.claude/settings.json` | your claude.ai login, advisor, `/model` shows only gateway models |
| `codex` | `~/.codex/config.toml` | your login, web search, subagents, apps, MCP servers from `config.toml`, Codex's own thread and worktree tools, `apply_patch` (files are edited with shell commands) |
| `agy` | `~/.agent-setup/bin/agy.cmd`, put first on your PATH | your Google login and its built-in models |

Claude Code:
- API keys and tokens set in your shell are blanked, so they are not sent to the gateway
- Background work uses the gateway everyday model (auto-picked latest from `/v1/models`, or your override)
- A project's own `.claude/settings.json` still wins over these settings
- After you switch back, `settings.json` keeps `ANTHROPIC_BASE_URL` and the four `ANTHROPIC_DEFAULT_*_MODEL` keys in `env` set to `""`. **Do not delete them.** An open window keeps a removed key, and would send your own login to the gateway
- A window that was open during a switch can keep the advisor and 1M context off until you open a new one
- If you set `ANTHROPIC_BASE_URL` in your shell, that blank wins over it. Put it in `settings.json` instead

Codex:
- MCP servers added after the switch stay on until you run `setup` again

agy:
- A small local bridge runs on `127.0.0.1` while it is open
- Works from PowerShell and cmd. Git Bash, and apps that start `agy.exe` directly, still use your own login
- Commands like `agy update`, `agy models` or `agy plugin` run without the gateway
- Installing or updating agy can move it back to the front of your PATH. Run `setup` again
- The `/model` list has no fixed order, so type to search. Gateway models show an `unused-` or `exp-` id. Built-in Google entries stay listed but also go to the gateway: Argon and Pro run the smart model, the rest run the everyday model
- If a window is force killed, remove `modelProvider` and `customModelsConfig` from `~/.gemini/antigravity-cli/settings.json` and check the model

## Output

- `✓` `ok`: already right
- `+` `added`: was missing, added now
- `~` `updated`: changed to match the kit
- `◦` `kept`: yours differs, left untouched
- `·` `skipped`: does not apply on this PC
- `!` `todo`: needs one manual step (first login or Codex hook approval)
- `×` `failed`: did not work

## Kit & backups

- `kit/settings.json`: `force` and `fill` settings for Claude, `plugins`, `codex`, and `agy`
- `kit/claude`, `kit/codex`, `kit/agy`, `kit/shared`: templates, agents, mods, and hooks
- `kit/shared/unused`: gateway key reader, live `/v1/models` catalog fetcher, and agy bridge
- Replaced files are backed up to `~/.agent-setup/backups/*` (logins and tokens are never copied)

Token Optimizer has a noncommercial license; check it before commercial use.
