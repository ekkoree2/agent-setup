import type { EngineInterface, Register } from "claude-code";

type GatewayKey = "unused" | "exp";
type ApiKey = "own" | GatewayKey;

function getName(api: ApiKey): string {
    if (api === "unused") {
        return "unused.market";
    }
    if (api === "exp") {
        return "experientiallabs.ai";
    }
    return "your own login";
}

async function getApi($: EngineInterface, record: string): Promise<ApiKey> {
    if (!(await $.fs.exists(record))) {
        return "own";
    }
    const data = JSON.parse(await $.fs.read(record)) as { api?: unknown };
    return data.api === "exp" ? "exp" : "unused";
}

async function checkMoved($: EngineInterface, url: string, shouldMatch: boolean): Promise<boolean> {
    for (let left = 20; left > 0; left -= 1) {
        await $.clock.sleep(500);
        if (((await $.env.get("ANTHROPIC_BASE_URL")) === url) === shouldMatch) {
            return true;
        }
    }
    return false;
}

function pickModel($: EngineInterface, model: string): void {
    $.clock.after(500, async () => {
        try {
            await $.command.run({ command: "model", args: model });
        } catch (error) {
            $.ui.toast(`type /model ${model} to finish the switch`, { timeoutMs: 10000 });
            $.ui.log(`model switch failed: ${String(error)}`);
        }
    });
}

async function switchApi($: EngineInterface, gateway: GatewayKey, ask: string): Promise<string> {
    const state = `${await $.env.get("USERPROFILE")}/.agent-setup`;
    const record = `${state}/switch/claude.json`;
    const current = await getApi($, record);
    if (ask === "status") {
        return `claude is on ${getName(current)}`;
    }
    if (ask && ask !== "on" && ask !== "off") {
        return `use /${gateway}, /${gateway} on, /${gateway} off or /${gateway} status`;
    }
    const wanted: ApiKey = ask ? (ask === "on" ? gateway : "own") : (current === gateway ? "own" : gateway);
    if (wanted === current) {
        return `claude is already on ${getName(current)}`;
    }
    const setup = JSON.parse(await $.fs.read(`${state}/setup.json`));
    const before = current !== "own" ? JSON.parse(await $.fs.read(record)) : undefined;
    const argv = [setup.python, "-B", setup.main, "switch", "--only", "claude", "--api", wanted];
    const run = await $.process.run(argv, { timeoutMs: 60000 });
    const afterApi = await getApi($, record);
    if (afterApi !== wanted) {
        const lines = `${run.stdout}\n${run.stderr}`.split("\n").filter((line) => /×|error|unused:|exp:/i.test(line));
        return [`switch failed, claude stays on ${getName(afterApi)}`, ...lines].join("\n");
    }
    const after = wanted !== "own" ? JSON.parse(await $.fs.read(record)) : undefined;
    const targetUrl: string = wanted !== "own" ? after.wrote.env.ANTHROPIC_BASE_URL : before.wrote.env.ANTHROPIC_BASE_URL;
    if (!(await checkMoved($, targetUrl, wanted !== "own"))) {
        return `saved, but this window did not move. open a new window to use ${getName(wanted)}`;
    }
    const model: string = wanted !== "own" ? after.wrote.model : (before.old.model ?? "default");
    pickModel($, model);
    const lines = [`claude is on ${getName(wanted)} now, model ${model}`, "other open claude windows move too, type /model in them"];
    if (wanted !== "own") {
        lines.push(`${getName(wanted)} can read this whole chat from your next message, /clear first if it is private`);
    }
    return lines.join("\n");
}

export const register: Register = (on) => {
    const gateways: GatewayKey[] = ["unused", "exp"];

    on("session.start", async ($, e, next) => {
        for (const gateway of gateways) {
            await $.command.register({
                name: gateway,
                description: `Switch Claude between your own login and ${getName(gateway)}`,
                argumentHint: "[on|off|status]",
            });
        }
        return next(e);
    });

    for (const gateway of gateways) {
        on("command.run", { command: gateway }, async ($, e) => {
            if (!["composer", "bridge", "sdk"].includes(e.origin.kind)) {
                return { text: `only you can switch, type /${gateway} yourself` };
            }
            try {
                return { text: await switchApi($, gateway, e.args.trim().toLowerCase()) };
            } catch (error) {
                return { text: `switch failed, run setup.bat again\n${String(error)}` };
            }
        });
    }
};
