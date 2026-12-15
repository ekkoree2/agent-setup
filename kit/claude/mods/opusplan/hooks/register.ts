import type { EngineInterface, Register, SessionMessage, TurnStepInput } from "claude-code";

type Tier = "opus" | "sonnet" | "haiku";
type Level = "low" | "medium" | "high" | "xhigh" | "max";
type Pick = { tier: Tier; reason: string; isBuild?: boolean };
type Errors = { row: number; step: number; total: number };
type EffortValue = TurnStepInput["effort"];

function stripVariant(model: string): string {
    return model.replace(/\[.*\]$/, "").trim();
}

function getLevel(value: unknown): Level | undefined {
    if (value === "low" || value === "medium" || value === "high" || value === "xhigh" || value === "max") {
        return value;
    }
    return undefined;
}

async function getEnvModel($: EngineInterface, tier: Tier): Promise<string> {
    const value = tier === "opus"
        ? await $.env.get("ANTHROPIC_DEFAULT_OPUS_MODEL")
        : tier === "sonnet"
            ? await $.env.get("ANTHROPIC_DEFAULT_SONNET_MODEL")
            : await $.env.get("ANTHROPIC_DEFAULT_HAIKU_MODEL");
    return stripVariant(value ?? "");
}

async function getBuild($: EngineInterface, reason: string): Promise<Pick> {
    return (await getEnvModel($, "haiku")) ? { tier: "sonnet", reason } : { tier: "haiku", reason, isBuild: true };
}

async function isOpusPlan($: EngineInterface): Promise<boolean> {
    const rows = await $.config.list();
    const model = rows.find((row) => row.key === "model")?.value;
    return typeof model === "string" && (model === "opusplan" || model.startsWith("opusplan["));
}

async function isPlanOpus($: EngineInterface, model: string): Promise<boolean> {
    const clean = stripVariant(model).toLowerCase();
    if (!clean) {
        return false;
    }
    const opus = (await getEnvModel($, "opus")).toLowerCase();
    const sonnet = (await getEnvModel($, "sonnet")).toLowerCase();
    if (opus) {
        return clean === opus && opus !== sonnet;
    }
    return /\bopus\b|claude-opus/i.test(clean);
}

function getHistory(messages: readonly SessionMessage[], currentText: string): { text: string; hasPrior: boolean } {
    const spoken = messages.filter((message) => message.text.trim());
    const last = spoken[spoken.length - 1];
    if (last && last.role === "user" && last.text.trim() === currentText.trim()) {
        spoken.pop();
    }
    const hasPrior = spoken.some((message) => message.role === "assistant");
    if (spoken.length === 0) {
        return { text: "", hasPrior: false };
    }
    const asks = spoken.filter((message) => message.role === "user").slice(-4);
    const reply = spoken.filter((message) => message.role === "assistant").slice(-1);
    const lines: string[] = [];
    if (asks.length > 0) {
        lines.push("earlier requests:", ...asks.map((message) => `- ${message.text.slice(0, 300)}`));
    }
    if (reply.length > 0) {
        lines.push("last reply:", ...reply.map((message) => message.text.slice(-800)));
    }
    return { text: lines.join("\n"), hasPrior };
}

async function classify($: EngineInterface, text: string, last: Pick | undefined): Promise<Pick> {
    try {
        const raw = await $.session.messages({ last: 10 });
        const messages = Array.isArray(raw) ? raw : [];
        const history = getHistory(messages, text);
        const parts: string[] = [];
        if (history.text) {
            parts.push(history.text);
        }
        if (history.hasPrior && last) {
            parts.push(`previous tier: ${last.isBuild ? "build" : last.tier}`);
        }
        parts.push(`new request:\n${text.slice(0, 2000)}`);
        const reply = await $.model.complete({
            model: "haiku",
            system: [
                "You route one user turn in a coding chat to the right model tier. Never answer the user.",
                "Reply with exactly two lines:",
                "reason: <few words>",
                "tier: <opus, sonnet, build or haiku>",
                "",
                "opus: ideas, brainstorming, planning, architecture, design, tradeoffs, advice, strategy, code or security review, concurrency, deep explanation, open-ended or unclear problems, hard debugging where the cause is unknown.",
                "build: implementation, writing or editing code, building an agreed plan or feature, clear bug fixes, tests, refactoring, docs, config changes, or saying yes/go ahead to build what was just planned.",
                "sonnet: the same kind of work when a small mistake does real harm or is hard to notice: logins and secrets, payments, deleting or migrating real data, releases, or a change across many files.",
                "haiku: quick trivial turns: typos, single small renames, formatting, running a command or test, git status/diff/log, simple lookups, short factual questions, or brief chat like thanks/ok.",
                "",
                "When unsure between opus and build, pick opus for thinking/ideas/planning and build for building/coding.",
                "When unsure between haiku and build, pick build.",
            ].join("\n"),
            prompt: parts.join("\n"),
            effort: "low",
            timeoutMs: 10000,
        });
        if (!reply.isAnswered) {
            return { tier: "sonnet", reason: "fallback" };
        }
        const match = /tier:\W*(opus|sonnet|build|haiku)\b/i.exec(reply.text)
            ?? /\b(opus|sonnet|haiku)\b/i.exec(reply.text);
        const tier = (match?.[1]?.toLowerCase() as Tier | "build" | undefined) ?? "sonnet";
        const reason = /reason:\s*(.+)/i.exec(reply.text)?.[1]?.trim().slice(0, 48) ?? "";
        return tier === "build" ? await getBuild($, reason) : { tier, reason };
    } catch {
        return { tier: "sonnet", reason: "fallback" };
    }
}

async function getEffort(
    $: EngineInterface,
    pick: Pick,
    currentModel: string,
    currentEffort: EffortValue,
): Promise<EffortValue> {
    const { tier, isBuild } = pick;
    const envEffort = getLevel(await $.env.get("CLAUDE_CODE_EFFORT_LEVEL"));
    if (envEffort) {
        return tier === "haiku" && !isBuild ? "low" : envEffort;
    }
    const target = await getEnvModel($, tier);
    if (tier === "haiku") {
        const sonnet = await getEnvModel($, "sonnet");
        if (target && target.toLowerCase() === sonnet.toLowerCase()) {
            return "low";
        }
    }
    const raw = await $.settings.read({ key: "modelSettings" });
    const settings = raw && typeof raw === "object" && !Array.isArray(raw)
        ? (raw as Record<string, { effortLevel?: unknown }>)
        : {};
    const findByName = (name: string): Level | undefined => {
        const wanted = stripVariant(name).toLowerCase();
        if (!wanted) {
            return undefined;
        }
        for (const [key, entry] of Object.entries(settings)) {
            if (stripVariant(key).toLowerCase() === wanted) {
                return getLevel(entry?.effortLevel);
            }
        }
        return undefined;
    };
    if (target) {
        const found = findByName(target);
        if (found) {
            return found;
        }
    } else {
        const cleanCurrent = stripVariant(currentModel).toLowerCase();
        if (cleanCurrent.startsWith(`claude-${tier}-`)) {
            const found = findByName(cleanCurrent);
            if (found) {
                return found;
            }
        }
        const matches = Object.keys(settings)
            .filter((key) => stripVariant(key).toLowerCase().startsWith(`claude-${tier}-`))
            .sort()
            .reverse();
        for (const key of matches) {
            const found = getLevel(settings[key]?.effortLevel);
            if (found) {
                return found;
            }
        }
    }
    if (tier === "haiku") {
        return isBuild ? "medium" : "low";
    }
    if (tier === "opus") {
        return "high";
    }
    return currentEffort;
}

async function getStatus($: EngineInterface, pick: Pick, effort: EffortValue): Promise<string> {
    const mapped = await getEnvModel($, pick.tier);
    const name = mapped || pick.tier;
    const level = effort === undefined ? "" : ` · ${String(effort)}`;
    const why = pick.reason ? ` (${pick.reason})` : "";
    return `opusplan: ${name}${level}${why}`;
}

export const register: Register = (on) => {
    const prompts = new Map<string, string>();
    const picks = new Map<string, Pick>();
    const errors = new Map<string, Errors>();
    let last: Pick | undefined;
    let activeTurnId = "";
    let hasStatus = false;

    on("turn.start", ($, e, next) => {
        if (e.agentId !== undefined) {
            return next(e);
        }
        if (prompts.size >= 32) {
            prompts.clear();
        }
        prompts.set(e.turnId, e.text);
        activeTurnId = e.turnId;
        return next(e);
    });

    on("tool.call", async ($, e, next) => {
        const ran = await next(e);
        const count = errors.get(activeTurnId);
        if (e.agentId === undefined && count && ran.deny === undefined && ran.isError) {
            count.step += 1;
            count.total += 1;
        }
        return ran;
    });

    on("turn.complete", ($, e, next) => {
        if (e.agentId !== undefined) {
            return next(e);
        }
        prompts.delete(e.turnId);
        picks.delete(e.turnId);
        errors.delete(e.turnId);
        return next(e);
    });

    on("turn.step", async function* ($, e, next) {
        if (e.agentId !== undefined) {
            return yield* next(e);
        }
        if (!(await isOpusPlan($))) {
            if (hasStatus) {
                $.ui.status(undefined);
                hasStatus = false;
            }
            return yield* next(e);
        }
        let pick = picks.get(e.turnId);
        if (!pick) {
            const text = prompts.get(e.turnId) ?? "";
            const trimmed = text.trim();
            if (await isPlanOpus($, e.model)) {
                pick = { tier: "opus", reason: "plan mode" };
            } else if (!trimmed) {
                pick = { ...(last ?? { tier: "sonnet" }), reason: "continue" };
            } else if (/^This session is being continued from a previous conversation\b/i.test(trimmed)) {
                pick = { ...(last ?? { tier: "sonnet" }), reason: "after compact" };
            } else {
                pick = await classify($, text, last);
            }
            if (picks.size >= 32) {
                picks.clear();
                errors.clear();
            }
            picks.set(e.turnId, pick);
            errors.set(e.turnId, { row: 0, step: 0, total: 0 });
        }
        const count = errors.get(e.turnId);
        if (count) {
            count.row = count.step > 0 ? count.row + 1 : 0;
            count.step = 0;
        }
        if (pick.isBuild && count && (count.row >= 2 || count.total >= 3)) {
            pick = { tier: "opus", reason: "stepped up after errors" };
            picks.set(e.turnId, pick);
        } else if (pick.tier === "haiku" && !pick.isBuild && e.index >= 3) {
            pick = await getBuild($, "stepped up from quick");
            picks.set(e.turnId, pick);
        }
        last = pick;
        const effort = await getEffort($, pick, e.model, e.effort);
        $.ui.status(await getStatus($, pick, effort));
        hasStatus = true;
        return yield* next({ ...e, model: pick.tier, effort });
    });
};
