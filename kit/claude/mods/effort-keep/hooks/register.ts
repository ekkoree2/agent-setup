import type { EngineInterface, Register, TurnStepInput } from "claude-code";

type Level = "low" | "medium" | "high" | "xhigh" | "max";
type Settings = { modelSettings?: Record<string, { effortLevel?: unknown }> };

const LEVELS: Level[] = ["low", "medium", "high", "xhigh", "max"];

function stripVariant(model: string): string {
    return model.replace(/\[.*\]$/, "").trim();
}

function getLevel(value: TurnStepInput["effort"]): Level | undefined {
    return typeof value === "string" && LEVELS.includes(value) ? value : undefined;
}

async function isOpusPlan($: EngineInterface): Promise<boolean> {
    const rows = await $.config.list();
    const model = rows.find((row) => row.key === "model")?.value;
    return typeof model === "string" && (model === "opusplan" || model.startsWith("opusplan["));
}

function findEntry(settings: Settings, model: string): { effortLevel?: unknown } | undefined {
    const wanted = model.toLowerCase();
    for (const [key, entry] of Object.entries(settings.modelSettings ?? {})) {
        if (key.toLowerCase() === wanted) {
            return entry;
        }
    }
    return undefined;
}

export const register: Register = (on) => {
    on("turn.step", async function* ($, e, next) {
        if (e.agentId !== undefined) {
            return yield* next(e);
        }
        if (!(await $.env.get("ANTHROPIC_BASE_URL")) || (await $.env.get("CLAUDE_CODE_EFFORT_LEVEL")) || await isOpusPlan($)) {
            return yield* next(e);
        }
        const level = getLevel(e.effort);
        const model = stripVariant(e.model);
        if (!level || !model) {
            return yield* next(e);
        }
        const saved = level === "max" ? "xhigh" : level;
        try {
            const path = `${await $.env.get("USERPROFILE")}/.claude/settings.json`;
            const settings = JSON.parse(await $.fs.read(path)) as Settings;
            const entry = findEntry(settings, model);
            if (entry) {
                if (entry.effortLevel === saved) {
                    return yield* next(e);
                }
                entry.effortLevel = saved;
            } else {
                settings.modelSettings = { ...settings.modelSettings, [model]: { effortLevel: saved } };
            }
            await $.fs.write(path, `${JSON.stringify(settings, null, 2)}\n`);
            const note = level === "max" ? "max is session-only, " : "";
            $.ui.toast(`effort-keep: ${note}${saved} saved for ${model}`, { timeoutMs: 6000 });
        } catch {
            return yield* next(e);
        }
        return yield* next(e);
    });
};
