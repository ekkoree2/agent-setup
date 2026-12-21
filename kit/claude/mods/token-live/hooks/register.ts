import type { EngineInterface, Register, TurnUsage } from "claude-code";

type Totals = { cached: number; new: number; out: number };

type Chat = { log: string; totals: Totals };

function getCount(amount: number): string {
    return amount.toLocaleString("en-US");
}

async function loadTotals($: EngineInterface, path: string): Promise<Totals> {
    try {
        const state = `${await $.env.get("USERPROFILE")}/.agent-setup`;
        const setup = JSON.parse(await $.fs.read(`${state}/setup.json`));
        const run = await $.process.run([setup.python, "-B", `${state}/hooks/tokens.py`, "claude", path], { timeoutMs: 10000 });
        const totals = JSON.parse(run.stdout);
        return { cached: Number(totals.cached) || 0, new: Number(totals.new) || 0, out: Number(totals.out) || 0 };
    } catch {
        return { cached: 0, new: 0, out: 0 };
    }
}

function show($: EngineInterface, chat: Chat): void {
    const { cached, new: fresh, out } = chat.totals;
    const input = cached + fresh;
    $.ui.status(input + out === 0 ? undefined : `${getCount(input + out)} total · ${getCount(input)} in (${getCount(cached)} cached) · ${getCount(out)} out`);
}

async function load($: EngineInterface, chat: Chat): Promise<void> {
    const { transcriptPath } = await $.session.info();
    if (transcriptPath === chat.log) {
        return;
    }
    chat.log = transcriptPath;
    chat.totals = await loadTotals($, transcriptPath);
    show($, chat);
}

function add(totals: Totals, usage: TurnUsage): void {
    totals.cached += usage.cache_read_input_tokens ?? 0;
    totals.new += (usage.input_tokens ?? 0) + (usage.cache_creation_input_tokens ?? 0);
    totals.out += usage.output_tokens ?? 0;
}

export const register: Register = (on) => {
    const chat: Chat = { log: "", totals: { cached: 0, new: 0, out: 0 } };

    on("session.start", async ($, e, next) => {
        const done = await next(e);
        await load($, chat);
        return done;
    });

    on("turn.start", async ($, e, next) => {
        await load($, chat);
        return next(e);
    });

    on("turn.step", async function* ($, e, next) {
        const done = yield* next(e);
        if (done.usage) {
            add(chat.totals, done.usage);
            show($, chat);
        }
        return done;
    });
};
