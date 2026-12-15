import type { On } from "claude-code";
import { expect, mock, test } from "claude-code/testing";

type ApiKey = "own" | "unused" | "exp";
type World = { api: ApiKey; seen: string[] };

const urls: Record<"unused" | "exp", string> = {
    unused: "https://api.unused.market",
    exp: "https://api.experientiallabs.ai",
};

const models: Record<"unused" | "exp", string> = {
    unused: "glm-5.3",
    exp: "glm-5.4",
};

const presentation = { isFullscreen: false, columns: 80 };

function setup(on: On, api: ApiKey, isBroken: boolean): World {
    const world: World = { api, seen: [] };
    on("session.start", ($, e) => ({ cwd: e.cwd }));
    on("command.register", ($, e) => ({ value: { command: e.name } }));
    on("env.get", ($, e) => ({
        value: e.name === "USERPROFILE" ? "C:/home" : world.api === "own" ? "" : urls[world.api],
    }));
    on("fs.exists", () => ({ value: world.api !== "own" }));
    on("fs.read", ($, e) => {
        if (e.path.endsWith("setup.json")) {
            return { value: JSON.stringify({ python: "python", main: "main.py" }) };
        }
        const active = world.api === "own" ? "unused" : world.api;
        return {
            value: JSON.stringify({
                api: active,
                wrote: { model: models[active], env: { ANTHROPIC_BASE_URL: urls[active] } },
                old: { model: "sonnet" },
            }),
        };
    });
    on("process.run", ($, e) => {
        const wanted = (e.argv[e.argv.length - 1] ?? "") as ApiKey;
        world.seen.push(wanted);
        if (!isBroken) {
            world.api = wanted;
        }
        return {
            value: {
                exitCode: isBroken ? 1 : 0,
                stdout: isBroken ? "× no api key" : "",
                stderr: "",
                isStdoutTruncated: false,
                isStderrTruncated: false,
            },
        };
    });
    on("command.run", ($, e) => {
        world.seen.push(`/${e.command} ${e.args}`);
        return { text: "" };
    });
    return world;
}

for (const [name, command, api, args, expected, said] of [
    ["no argument switches unused on", "unused", "own", "", ["unused", "/model glm-5.3"], "claude is on unused.market now"],
    ["no argument switches unused back", "unused", "unused", "", ["own", "/model sonnet"], "claude is on your own login now"],
    ["on while on unused does nothing", "unused", "unused", "on", [], "claude is already on unused.market"],
    ["status does nothing", "unused", "own", "status", [], "claude is on your own login"],
    ["a wrong word does nothing", "unused", "own", "maybe", [], "use /unused"],
    ["exp switches on from own", "exp", "own", "", ["exp", "/model glm-5.4"], "claude is on experientiallabs.ai now"],
    ["exp switches directly from unused", "exp", "unused", "on", ["exp", "/model glm-5.4"], "claude is on experientiallabs.ai now"],
    ["exp bare command switches directly from unused", "exp", "unused", "", ["exp", "/model glm-5.4"], "claude is on experientiallabs.ai now"],
    ["exp off returns to own", "exp", "exp", "off", ["own", "/model sonnet"], "claude is on your own login now"],
    ["exp status reports active gateway", "exp", "exp", "status", [], "claude is on experientiallabs.ai"],
] as const) {
    test(name, async ($, on) => {
        const clock = mock.clock(on);
        const world = setup(on, api, false);
        await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
        const run = $.command.run({ command, args, origin: { kind: "composer" }, presentation });
        await clock.advance(1000);
        const answer = await run;
        await clock.advance(1000);
        expect(answer.text).toContain(said);
        expect(world.seen).toEqual([...expected]);
    });
}

test("a failed switch says why and keeps the model", async ($, on) => {
    const clock = mock.clock(on);
    const world = setup(on, "unused", true);
    await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
    const run = $.command.run({ command: "exp", args: "on", origin: { kind: "composer" }, presentation });
    await clock.advance(1000);
    const answer = await run;
    await clock.advance(1000);
    expect(answer.text).toContain("switch failed, claude stays on unused.market");
    expect(answer.text).toContain("no api key");
    expect(world.seen).toEqual(["exp"]);
});

test("a scheduled run cannot switch", async ($, on) => {
    const world = setup(on, "own", false);
    await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
    const answer = await $.command.run({ command: "exp", args: "on", origin: { kind: "scheduled-trigger" }, presentation });
    expect(answer.text).toContain("only you can switch");
    expect(world.seen).toEqual([]);
});
