import type { ModelUsage, On } from "claude-code";
import type { Engine } from "claude-code/testing";
import { expect, test } from "claude-code/testing";

type World = {
    log: string;
    stdout: string;
    usage: ModelUsage | null;
    runs: string[][];
    statuses: Array<string | undefined>;
};

function setup(on: On): World {
    const world: World = {
        log: "C:/chats/one.jsonl",
        stdout: JSON.stringify({ cached: 6_000_000, new: 20_000, out: 68_000 }),
        usage: { input_tokens: 500, cache_creation_input_tokens: 1500, cache_read_input_tokens: 400_000, output_tokens: 1000 },
        runs: [],
        statuses: [],
    };
    on("session.start", ($, e) => ({ cwd: e.cwd }));
    on("turn.start", ($, e) => ({ turnId: e.turnId }));
    on("session.info", () => ({ value: { transcriptPath: world.log } }));
    on("env.get", () => ({ value: "C:/home" }));
    on("fs.read", () => ({ value: JSON.stringify({ python: "py.exe" }) }));
    on("process.run", ($, e) => {
        world.runs.push([...e.argv]);
        return { value: { exitCode: 0, stdout: world.stdout, stderr: "", isStdoutTruncated: false, isStderrTruncated: false } };
    });
    on("ui.status", ($, e) => {
        world.statuses.push(e.text);
        return { value: undefined };
    });
    on("turn.step", async function* ($, e) {
        return {
            turnId: e.turnId,
            index: e.index,
            answer: "done",
            toolUses: [],
            stopReason: "end_turn",
            usage: world.usage && { ...world.usage, model: e.model },
        };
    });
    return world;
}

async function runStep($: Engine, agentId?: string): Promise<void> {
    const stream = $.turn.step({ turnId: "t1", index: 0, model: "opus", messageCount: 1, ...(agentId ? { agentId } : {}) });
    for await (const chunk of stream) {
        void chunk;
    }
    await stream.result;
}

test("starts from the log and adds every call, subagents too", async ($, on) => {
    const world = setup(on);
    await $.turn.start({ turnId: "t1", text: "go" });
    expect(world.runs).toEqual([["py.exe", "-B", "C:/home/.agent-setup/hooks/tokens.py", "claude", "C:/chats/one.jsonl"]]);
    expect(world.statuses.at(-1)).toBe("6,088,000 total · 6,020,000 in (6,000,000 cached) · 68,000 out");
    await runStep($);
    expect(world.statuses.at(-1)).toBe("6,491,000 total · 6,422,000 in (6,400,000 cached) · 69,000 out");
    await runStep($, "helper");
    expect(world.statuses.at(-1)).toBe("6,894,000 total · 6,824,000 in (6,800,000 cached) · 70,000 out");
});

test("reads the log once per chat and again for another chat", async ($, on) => {
    const world = setup(on);
    await $.turn.start({ turnId: "t1", text: "go" });
    await $.turn.start({ turnId: "t2", text: "more" });
    expect(world.runs.length).toBe(1);
    world.log = "C:/chats/two.jsonl";
    world.stdout = JSON.stringify({ cached: 0, new: 0, out: 0 });
    await $.turn.start({ turnId: "t3", text: "new" });
    expect(world.runs.length).toBe(2);
    expect(world.statuses.at(-1)).toBe(undefined);
});

test("a call without usage changes nothing and a broken reader starts at zero", async ($, on) => {
    const world = setup(on);
    world.stdout = "broken";
    await $.turn.start({ turnId: "t1", text: "go" });
    world.usage = null;
    await runStep($);
    expect(world.statuses).toEqual([undefined]);
    world.usage = { input_tokens: 5, cache_creation_input_tokens: 0, cache_read_input_tokens: 0, output_tokens: 7 };
    await runStep($);
    expect(world.statuses.at(-1)).toBe("12 total · 5 in (0 cached) · 7 out");
});
