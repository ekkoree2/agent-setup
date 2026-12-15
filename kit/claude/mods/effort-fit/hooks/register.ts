import type { EngineInterface, Register, SessionMessage, TurnStepToolUse } from "claude-code";

type Tier = "deep" | "normal" | "quick";
type Level = "low" | "medium" | "high" | "xhigh" | "max";
type Pick = { tier: Tier; reason: string };
type TurnState = {
    lastTools: readonly TurnStepToolUse[];
    stepErrors: number;
    errorStreak: number;
    totalErrors: number;
    hasEdited: boolean;
};

const ORDER: Level[] = ["low", "medium", "high", "xhigh", "max"];

function stripVariant(model: string): string {
    return model.replace(/\[.*\]$/, "").trim();
}

function getLevel(value: unknown): Level | undefined {
    return ORDER.includes(value as Level) ? (value as Level) : undefined;
}

function isLower(one: Level, two: Level): boolean {
    return ORDER.indexOf(one) < ORDER.indexOf(two);
}

function getCap(tier: Tier): Level | undefined {
    if (tier === "quick") {
        return "low";
    }
    if (tier === "normal") {
        return "medium";
    }
    return undefined;
}

function parseTier(raw: string): Tier | undefined {
    const word = raw.toLowerCase();
    if (word === "deep" || word === "opus") {
        return "deep";
    }
    if (word === "normal" || word === "sonnet") {
        return "normal";
    }
    if (word === "quick" || word === "haiku") {
        return "quick";
    }
    return undefined;
}

async function isOpusPlan($: EngineInterface): Promise<boolean> {
    const rows = await $.config.list();
    const model = rows.find((row) => row.key === "model")?.value;
    return typeof model === "string" && (model === "opusplan" || model.startsWith("opusplan["));
}

async function getConfigured($: EngineInterface, model: string): Promise<Level | undefined> {
    const raw = await $.settings.read({ key: "modelSettings" });
    const settings = raw && typeof raw === "object" && !Array.isArray(raw)
        ? (raw as Record<string, { effortLevel?: unknown }>)
        : {};
    const wanted = stripVariant(model).toLowerCase();
    if (!wanted) {
        return undefined;
    }
    for (const [key, entry] of Object.entries(settings)) {
        if (stripVariant(key).toLowerCase() === wanted) {
            return getLevel(entry?.effortLevel);
        }
    }
    return undefined;
}

function getHistory(messages: readonly SessionMessage[], currentText: string): string {
    const spoken = messages.filter((message) => message.text.trim());
    const last = spoken[spoken.length - 1];
    if (last && last.role === "user" && last.text.trim() === currentText.trim()) {
        spoken.pop();
    }
    const asks = spoken.filter((message) => message.role === "user").slice(-3);
    const reply = spoken.filter((message) => message.role === "assistant").slice(-1);
    const lines: string[] = [];
    if (asks.length > 0) {
        lines.push("earlier requests:", ...asks.map((message) => `- ${message.text.slice(0, 220)}`));
    }
    if (reply.length > 0) {
        lines.push("last reply:", ...reply.map((message) => message.text.slice(-500)));
    }
    return lines.join("\n");
}

function getFastPick(text: string, lastTier: Tier | undefined): Pick | undefined {
    const trimmed = text.trim();
    if (!trimmed) {
        return lastTier ? { tier: lastTier, reason: "continue" } : undefined;
    }
    if (/^This session is being continued from a previous conversation\b/i.test(trimmed)) {
        return { tier: lastTier ?? "normal", reason: "after compact" };
    }
    if (trimmed.length <= 40 && /^(thanks|thank you|thx|ty|nice|cool|great|awesome|perfect|worked|works|lgtm|got it|ok thanks)[.!? ]*$/i.test(trimmed)) {
        return { tier: "quick", reason: "short ack" };
    }
    return undefined;
}

function isSearchBash(command: string): boolean {
    if (!command.trim() || /[><`]|<<|\$\(/.test(command)) {
        return false;
    }
    const parts = command.split(/&&|;/).map((part) => part.trim()).filter(Boolean);
    if (parts.length === 0) {
        return false;
    }
    let hasSearch = false;
    for (const part of parts) {
        const pipe = part.split("|").map((seg) => seg.trim()).filter(Boolean);
        if (pipe.length === 0) {
            return false;
        }
        const firstWords = (pipe[0] ?? "").split(/\s+/);
        const head = (firstWords[0] ?? "").replace(/^\.\//, "").toLowerCase();
        if (head === "cd") {
            if (pipe.length > 1) {
                return false;
            }
            continue;
        }
        const isFirstSearch = /^(ls|dir|find|tree|grep|rg|wc|pwd|which|where|stat)$/.test(head)
            || (head === "git" && /^(status|log|branch|rev-parse|ls-files)$/.test((firstWords[1] ?? "").toLowerCase()));
        if (!isFirstSearch) {
            return false;
        }
        for (const extra of pipe.slice(1)) {
            const pipeHead = (extra.split(/\s+/)[0] ?? "").toLowerCase();
            if (!/^(head|tail|wc|sort|uniq|grep|rg|cut|tr)$/.test(pipeHead)) {
                return false;
            }
        }
        hasSearch = true;
    }
    return hasSearch;
}

function isSearchTool(use: TurnStepToolUse): boolean {
    if (use.name === "Glob" || use.name === "Grep" || use.name === "ToolSearch") {
        return true;
    }
    if (use.name === "Bash" && use.input && typeof use.input === "object") {
        const cmd = (use.input as { command?: unknown }).command;
        return typeof cmd === "string" && isSearchBash(cmd);
    }
    return false;
}

async function classify($: EngineInterface, text: string): Promise<Pick | undefined> {
    try {
        const raw = await $.session.messages({ last: 10 });
        const messages = Array.isArray(raw) ? raw : [];
        const history = getHistory(messages, text);
        const parts: string[] = [];
        if (history) {
            parts.push(history);
        }
        parts.push(`new request:\n${text.slice(0, 2000)}`);
        const reply = await $.model.complete({
            model: "haiku",
            system: [
                "You pick the reasoning effort tier for one user turn in a coding chat. Never answer the user.",
                "Reply with exactly two lines:",
                "reason: <few words>",
                "tier: <deep, normal or quick>",
                "",
                "deep: architecture, system design, tradeoffs, brainstorming, planning complex multi-module changes, security/concurrency/protocol/anticheat math or invariants, deep code review, subtle algorithm design, or hard root-cause hunting where a previous fix failed or multiple subsystems interact.",
                "normal: everyday coding, implementing features or an agreed plan (yes/go ahead/do option 2), scoped bug fixes in a known module or feature, refactoring, writing tests, analyzing logs or pasted output, config/script edits, or normal explanations.",
                "quick: typos, single small renames, formatting, tiny one-line edits, running a command/test/build, git status/diff/log, simple lookups, short factual questions (what packet/file/line is it), brief confirmations or short answers (ok/done/c06).",
                "",
                "Default to normal for everyday coding and scoped bug fixes.",
                "Pick deep only when deep multi-step reasoning, subtle root causes, or design tradeoffs truly need extra thinking.",
                "Pick quick for simple lookups, factual questions, commands, and tiny edits.",
            ].join("\n"),
            prompt: parts.join("\n"),
            effort: "low",
            timeoutMs: 8000,
        });
        if (!reply.isAnswered) {
            return undefined;
        }
        const match = /tier:\W*(deep|normal|quick|opus|sonnet|haiku)\b/i.exec(reply.text)
            ?? /\b(deep|normal|quick|opus|sonnet|haiku)\b/i.exec(reply.text);
        const tier = match?.[1] ? parseTier(match[1]) : undefined;
        if (!tier) {
            return undefined;
        }
        const reason = /reason:\s*(.+)/i.exec(reply.text)?.[1]?.trim().slice(0, 48) ?? "";
        return { tier, reason };
    } catch {
        return undefined;
    }
}

export const register: Register = (on) => {
    const prompts = new Map<string, string>();
    const picks = new Map<string, Pick | undefined>();
    const states = new Map<string, TurnState>();
    let activeTurnId: string | undefined;
    let lastTier: Tier | undefined;
    let hasStatus = false;

    function getState(turnId: string): TurnState {
        let state = states.get(turnId);
        if (!state) {
            if (states.size >= 32) {
                states.clear();
            }
            state = { lastTools: [], stepErrors: 0, errorStreak: 0, totalErrors: 0, hasEdited: false };
            states.set(turnId, state);
        }
        return state;
    }

    on("turn.start", ($, e, next) => {
        if (e.agentId !== undefined) {
            return next(e);
        }
        if (prompts.size >= 32) {
            prompts.clear();
        }
        prompts.set(e.turnId, e.text);
        activeTurnId = e.turnId;
        getState(e.turnId);
        return next(e);
    });

    on("tool.call", async ($, e, next) => {
        const ran = await next(e);
        if (e.agentId !== undefined || !activeTurnId) {
            return ran;
        }
        const state = states.get(activeTurnId);
        if (!state) {
            return ran;
        }
        if (ran.deny !== undefined) {
            return ran;
        }
        if (ran.isError) {
            state.stepErrors += 1;
            state.totalErrors += 1;
        } else if (e.tool === "Edit" || e.tool === "Write") {
            state.hasEdited = true;
        }
        return ran;
    });

    on("turn.complete", ($, e, next) => {
        if (e.agentId !== undefined) {
            return next(e);
        }
        prompts.delete(e.turnId);
        picks.delete(e.turnId);
        states.delete(e.turnId);
        if (activeTurnId === e.turnId) {
            activeTurnId = undefined;
        }
        return next(e);
    });

    on("turn.step", async function* ($, e, next) {
        if (e.agentId !== undefined) {
            return yield* next(e);
        }
        activeTurnId = e.turnId;
        const state = getState(e.turnId);
        if (await isOpusPlan($) || await $.env.get("ANTHROPIC_BASE_URL") || await $.env.get("CLAUDE_CODE_EFFORT_LEVEL")) {
            if (hasStatus) {
                $.ui.status(undefined);
                hasStatus = false;
            }
            state.stepErrors = 0;
            state.errorStreak = 0;
            const done = yield* next(e);
            state.lastTools = done.toolUses;
            return done;
        }
        const configured = await getConfigured($, e.model);
        if (!configured || !isLower("medium", configured) || typeof e.effort !== "string") {
            state.stepErrors = 0;
            state.errorStreak = 0;
            const done = yield* next(e);
            state.lastTools = done.toolUses;
            return done;
        }
        let pick = picks.get(e.turnId);
        if (!picks.has(e.turnId)) {
            const text = prompts.get(e.turnId) ?? "";
            const fast = getFastPick(text, lastTier);
            if (!text.trim() || fast !== undefined) {
                pick = fast;
            } else {
                pick = await classify($, text);
                if (pick) {
                    lastTier = pick.tier;
                }
            }
            if (picks.size >= 32) {
                picks.clear();
            }
            picks.set(e.turnId, pick);
        }
        if (e.index > 0) {
            state.errorStreak = state.stepErrors > 0 ? state.errorStreak + 1 : 0;
        }
        if (pick?.tier === "quick" && (e.index >= 2 || state.totalErrors > 0 || state.hasEdited)) {
            pick = { tier: "normal", reason: "stepped up" };
            picks.set(e.turnId, pick);
            lastTier = "normal";
        } else if (pick?.tier === "normal" && (state.errorStreak >= 2 || state.totalErrors >= 3)) {
            pick = { tier: "deep", reason: "escalated after errors" };
            picks.set(e.turnId, pick);
        }
        let cap = pick ? getCap(pick.tier) : undefined;
        let reason = pick?.reason ?? "";
        if (!cap && e.index > 0 && state.stepErrors === 0 && state.lastTools.length > 0 && state.lastTools.every(isSearchTool)) {
            cap = "medium";
            reason = "search step";
        }
        state.stepErrors = 0;
        const current = getLevel(e.effort) ?? configured;
        if (!cap || !isLower(cap, current)) {
            if (hasStatus) {
                $.ui.status(undefined);
                hasStatus = false;
            }
            const done = yield* next(e);
            state.lastTools = done.toolUses;
            return done;
        }
        const why = reason ? ` (${reason})` : "";
        $.ui.status(`effort-fit: ${current} → ${cap}${why}`);
        hasStatus = true;
        const done = yield* next({ ...e, effort: cap });
        state.lastTools = done.toolUses;
        return done;
    });
};
