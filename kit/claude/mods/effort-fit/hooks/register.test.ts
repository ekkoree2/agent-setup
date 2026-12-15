import type { ModelCompleteResult, On, SessionMessage, TurnStepInput, TurnStepToolUse } from "claude-code";
import type { Engine } from "claude-code/testing";
import { expect, test } from "claude-code/testing";

type SeenStep = { model: string; effort: TurnStepInput["effort"] };

type World = {
    configModel: string;
    answer: string;
    isAnswered: boolean;
    shouldThrow: boolean;
    env: Record<string, string>;
    modelSettings: Record<string, { effortLevel?: string }>;
    messages: SessionMessage[];
    nextToolUses: TurnStepToolUse[];
    steps: SeenStep[];
    statuses: Array<string | undefined>;
    prompts: string[];
};

function setup(on: On, overrides: Partial<World> = {}): World {
    const world: World = {
        configModel: "sonnet",
        answer: "reason: build feature\ntier: normal",
        isAnswered: true,
        shouldThrow: false,
        env: {},
        modelSettings: {
            "claude-opus-5-5": { effortLevel: "xhigh" },
        },
        messages: [],
        nextToolUses: [],
        steps: [],
        statuses: [],
        prompts: [],
        ...overrides,
    };
    on("config.list", () => ({
        value: [
            {
                key: "model",
                label: "Model",
                kind: "choice",
                value: world.configModel,
                provider: { plugin: "engine", tier: "core" },
                isLocked: false,
            },
        ],
    }));
    on("env.get", ($, e) => ({ value: world.env[e.name] ?? "" }));
    on("settings.read", () => ({ value: { modelSettings: world.modelSettings } }));
    on("session.messages", () => ({ value: world.messages }));
    on("model.complete", ($, e) => {
        world.prompts.push(e.prompt);
        if (world.shouldThrow) {
            throw new Error("network down");
        }
        const usage = {
            input_tokens: 1,
            output_tokens: 1,
            cache_read_input_tokens: 0,
            cache_creation_input_tokens: 0,
        };
        const value: ModelCompleteResult = world.isAnswered
            ? { isAnswered: true, text: world.answer, usage }
            : { isAnswered: false, reason: "empty-reply", usage };
        return { value };
    });
    on("ui.status", ($, e) => {
        world.statuses.push(e.text);
        return { value: undefined };
    });
    on("turn.start", ($, e) => ({ turnId: e.turnId }));
    on("turn.complete", () => ({ text: "" }));
    on("turn.step", async function* ($, e) {
        world.steps.push({ model: e.model, effort: e.effort });
        const toolUses = world.nextToolUses;
        world.nextToolUses = [];
        return {
            turnId: e.turnId,
            index: e.index,
            answer: "done",
            toolUses,
            stopReason: toolUses.length > 0 ? "tool_use" : "end_turn",
            usage: null,
        };
    });
    return world;
}

async function runStep($: Engine, input: TurnStepInput): Promise<void> {
    const stream = $.turn.step(input);
    for await (const chunk of stream) {
        void chunk;
    }
    await stream.result;
}

for (const [name, prompt, answer, expectedEffort, expectStatus] of [
    ["hard thinking keeps the full effort", "brainstorm 3 architectures for the sync engine", "reason: architecture ideas\ntier: deep", "xhigh", false],
    ["implementation drops xhigh to medium", "implement option 2 and add tests", "reason: build feature\ntier: normal", "medium", true],
    ["quick checks drop to low", "fix typo in README line 12", "reason: tiny typo\ntier: quick", "low", true],
    ["legacy opus/sonnet/haiku replies still work", "fix typo in README line 12", "reason: tiny typo\ntier: haiku", "low", true],
] as const) {
    test(name, async ($, on) => {
        const world = setup(on, { answer });
        await $.turn.start({ turnId: "t1", text: prompt });
        await runStep($, { turnId: "t1", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });
        await $.turn.complete({ turnId: "t1", answer: "ok", durationMs: 100, isAborted: false, reason: "answer" });
        expect(world.steps).toEqual([{ model: "claude-opus-5-5", effort: expectedEffort }]);
        expect(world.prompts.length).toBe(1);
        if (expectStatus) {
            expect(world.statuses[0]).toContain(`xhigh → ${expectedEffort}`);
        }
    });
}

test("does not anchor the next turn with previous tier", async ($, on) => {
    const world = setup(on, { answer: "reason: architecture\ntier: deep" });
    await $.turn.start({ turnId: "t1", text: "design the anticheat bypass" });
    await runStep($, { turnId: "t1", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });
    await $.turn.complete({ turnId: "t1", answer: "done", durationMs: 100, isAborted: false, reason: "answer" });

    world.answer = "reason: short factual\ntier: quick";
    await $.turn.start({ turnId: "t2", text: "what packet is it" });
    await runStep($, { turnId: "t2", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 3 });
    expect(world.prompts[1]).not.toContain("previous tier");
    expect(world.steps[1]).toEqual({ model: "claude-opus-5-5", effort: "low" });
});

test("short social acks skip the judge and drop to low while go ahead still asks haiku", async ($, on) => {
    const world = setup(on, { answer: "reason: build agreed plan\ntier: normal" });
    await $.turn.start({ turnId: "a1", text: "thanks!" });
    await runStep($, { turnId: "a1", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });
    await $.turn.complete({ turnId: "a1", answer: "welcome", durationMs: 50, isAborted: false, reason: "answer" });
    expect(world.prompts.length).toBe(0);
    expect(world.steps[0]).toEqual({ model: "claude-opus-5-5", effort: "low" });

    await $.turn.start({ turnId: "a2", text: "go ahead" });
    await runStep($, { turnId: "a2", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 3 });
    expect(world.prompts.length).toBe(1);
    expect(world.steps[1]).toEqual({ model: "claude-opus-5-5", effort: "medium" });
});

test("post-compact continuation skips the judge and defaults safely", async ($, on) => {
    const world = setup(on);
    await $.turn.start({
        turnId: "p1",
        text: "This session is being continued from a previous conversation that ran out of context.",
    });
    await runStep($, { turnId: "p1", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });
    expect(world.prompts.length).toBe(0);
    expect(world.steps[0]).toEqual({ model: "claude-opus-5-5", effort: "medium" });
});

test("deep turns lower only pure search steps to medium and restore xhigh after reads, errors, execs, and edits", async ($, on) => {
    const world = setup(on, { answer: "reason: protocol math\ntier: deep" });
    on("tool.call", { tool: "Bash" }, ($, e) =>
        e.command.includes("fail")
            ? { isError: true as const, result: { stdout: "", stderr: "boom" } }
            : { result: { stdout: "ok", stderr: "", interrupted: false } },
    );

    await $.turn.start({ turnId: "d1", text: "debug why survivalfly flags on 1.2 timer stairs after our last patch" });

    world.nextToolUses = [{ name: "Grep", input: { pattern: "SurvivalFly" } }, { name: "Glob", input: { pattern: "**/*.java" } }];
    await runStep($, { turnId: "d1", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });

    world.nextToolUses = [{ name: "Read", input: { file_path: "SurvivalFly.java" } }];
    await runStep($, { turnId: "d1", index: 1, model: "claude-opus-5-5", effort: "xhigh", messageCount: 3 });

    world.nextToolUses = [{ name: "Bash", input: { command: "cd repo && ls src | head -n 20" } }];
    await runStep($, { turnId: "d1", index: 2, model: "claude-opus-5-5", effort: "xhigh", messageCount: 5 });

    world.nextToolUses = [{ name: "Bash", input: { command: "grep -n fail foo.java" } }];
    await runStep($, { turnId: "d1", index: 3, model: "claude-opus-5-5", effort: "xhigh", messageCount: 7 });
    await $.tool.call({ tool: "Bash", command: "grep -n fail foo.java" });

    world.nextToolUses = [{ name: "Bash", input: { command: "javap -c SurvivalFly" } }];
    await runStep($, { turnId: "d1", index: 4, model: "claude-opus-5-5", effort: "xhigh", messageCount: 9 });

    world.nextToolUses = [];
    await runStep($, { turnId: "d1", index: 5, model: "claude-opus-5-5", effort: "xhigh", messageCount: 11 });

    expect(world.steps.map((step) => step.effort)).toEqual([
        "xhigh",
        "medium",
        "xhigh",
        "medium",
        "xhigh",
        "xhigh",
    ]);
});

test("quick turns escalate to medium on edit, error, or depth, and normal turns escalate to xhigh after repeated errors", async ($, on) => {
    const world = setup(on, { answer: "reason: tiny lookup\ntier: quick" });
    on("tool.call", { tool: "Bash" }, () => ({ isError: true as const, result: { stdout: "", stderr: "fail" } }));

    await $.turn.start({ turnId: "q1", text: "check the packet id" });
    await runStep($, { turnId: "q1", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });
    await $.tool.call({ tool: "Bash", command: "bad" });
    await runStep($, { turnId: "q1", index: 1, model: "claude-opus-5-5", effort: "xhigh", messageCount: 3 });
    await $.tool.call({ tool: "Bash", command: "bad2" });
    await runStep($, { turnId: "q1", index: 2, model: "claude-opus-5-5", effort: "xhigh", messageCount: 5 });
    await $.turn.complete({ turnId: "q1", answer: "done", durationMs: 100, isAborted: false, reason: "answer" });

    expect(world.steps.map((step) => step.effort)).toEqual(["low", "medium", "xhigh"]);
});

test("a medium ceiling is left alone", async ($, on) => {
    const world = setup(on, {
        modelSettings: { "claude-sonnet-5-5": { effortLevel: "medium" } },
    });
    await $.turn.start({ turnId: "t1", text: "implement option 2 and add tests" });
    await runStep($, { turnId: "t1", index: 0, model: "claude-sonnet-5-5", effort: "medium", messageCount: 1 });
    expect(world.prompts.length).toBe(0);
    expect(world.steps).toEqual([{ model: "claude-sonnet-5-5", effort: "medium" }]);
});

test("a model without a ceiling is left alone", async ($, on) => {
    const world = setup(on, { modelSettings: {} });
    await $.turn.start({ turnId: "t1", text: "implement option 2 and add tests" });
    await runStep($, { turnId: "t1", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });
    expect(world.prompts.length).toBe(0);
    expect(world.steps).toEqual([{ model: "claude-opus-5-5", effort: "xhigh" }]);
});

test("opusplan mode and the gateway step aside", async ($, on) => {
    const world = setup(on);
    world.configModel = "opusplan";
    await $.turn.start({ turnId: "t1", text: "implement option 2 and add tests" });
    await runStep($, { turnId: "t1", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });
    world.configModel = "sonnet";
    world.env.ANTHROPIC_BASE_URL = "https://unused.market";
    await $.turn.start({ turnId: "t2", text: "implement option 3 as well" });
    await runStep($, { turnId: "t2", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 3 });
    expect(world.prompts.length).toBe(0);
    expect(world.steps).toEqual([
        { model: "claude-opus-5-5", effort: "xhigh" },
        { model: "claude-opus-5-5", effort: "xhigh" },
    ]);
});

test("a forced env effort level steps aside", async ($, on) => {
    const world = setup(on, { env: { CLAUDE_CODE_EFFORT_LEVEL: "xhigh" } });
    await $.turn.start({ turnId: "t1", text: "implement option 2 and add tests" });
    await runStep($, { turnId: "t1", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });
    expect(world.prompts.length).toBe(0);
    expect(world.steps).toEqual([{ model: "claude-opus-5-5", effort: "xhigh" }]);
});

test("subagent turns pass through untouched", async ($, on) => {
    const world = setup(on);
    await $.turn.start({ turnId: "a1", text: "search files", agentId: "sub-1" });
    await runStep($, { turnId: "a1", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1, agentId: "sub-1" });
    expect(world.prompts.length).toBe(0);
    expect(world.steps).toEqual([{ model: "claude-opus-5-5", effort: "xhigh" }]);
});

test("classifier silence keeps the full effort", async ($, on) => {
    const world = setup(on, { isAnswered: false });
    await $.turn.start({ turnId: "f1", text: "plan the release" });
    await runStep($, { turnId: "f1", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });

    world.isAnswered = true;
    world.shouldThrow = true;
    await $.turn.start({ turnId: "f2", text: "plan another release" });
    await runStep($, { turnId: "f2", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 3 });

    expect(world.steps).toEqual([
        { model: "claude-opus-5-5", effort: "xhigh" },
        { model: "claude-opus-5-5", effort: "xhigh" },
    ]);
});

test("continuation reuses the last cap without judging again", async ($, on) => {
    const world = setup(on);
    await $.turn.start({ turnId: "c1", text: "implement option 2 and add tests" });
    await runStep($, { turnId: "c1", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });
    await $.turn.complete({ turnId: "c1", answer: "here is part 1", durationMs: 100, isAborted: false, reason: "answer" });

    await $.turn.start({ turnId: "c2", text: "" });
    await runStep($, { turnId: "c2", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 2 });
    expect(world.prompts.length).toBe(1);
    expect(world.steps[1]).toEqual({ model: "claude-opus-5-5", effort: "medium" });
    expect(world.statuses[world.statuses.length - 1]).toContain("continue");
});

test("a variant model name still finds its ceiling", async ($, on) => {
    const world = setup(on);
    await $.turn.start({ turnId: "v1", text: "implement option 2 and add tests" });
    await runStep($, { turnId: "v1", index: 0, model: "claude-opus-5-5[1m]", effort: "xhigh", messageCount: 1 });
    expect(world.steps).toEqual([{ model: "claude-opus-5-5[1m]", effort: "medium" }]);
});

test("single error late in a normal turn keeps medium", async ($, on) => {
    const world = setup(on, { answer: "reason: build feature\ntier: normal" });
    on("tool.call", { tool: "Bash" }, () => ({ isError: true as const, result: { stdout: "", stderr: "exit 1" } }));

    await $.turn.start({ turnId: "n1", text: "implement the helper" });
    await runStep($, { turnId: "n1", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });
    await $.tool.call({ tool: "Bash", command: "test -f missing" });
    await runStep($, { turnId: "n1", index: 10, model: "claude-opus-5-5", effort: "xhigh", messageCount: 21 });
    await $.turn.complete({ turnId: "n1", answer: "done", durationMs: 100, isAborted: false, reason: "answer" });

    expect(world.steps.map((step) => step.effort)).toEqual(["medium", "medium"]);
});

test("denied tool calls do not escalate a normal turn", async ($, on) => {
    const world = setup(on, { answer: "reason: build feature\ntier: normal" });
    on("tool.call", { tool: "Bash" }, () => ({ deny: "auto-mode unavailable" }));

    await $.turn.start({ turnId: "n2", text: "implement the helper" });
    for (let index = 0; index < 4; index += 1) {
        await runStep($, { turnId: "n2", index, model: "claude-opus-5-5", effort: "xhigh", messageCount: index * 2 + 1 });
        await $.tool.call({ tool: "Bash", command: "rm -rf tmp" });
    }
    await $.turn.complete({ turnId: "n2", answer: "done", durationMs: 100, isAborted: false, reason: "answer" });

    expect(world.steps.map((step) => step.effort)).toEqual(["medium", "medium", "medium", "medium"]);
});

test("non-consecutive errors stay medium until a third error without poisoning post-compact continuation", async ($, on) => {
    const world = setup(on, { answer: "reason: build feature\ntier: normal" });
    on("tool.call", { tool: "Bash" }, ($, e) =>
        e.command.startsWith("fail")
            ? { isError: true as const, result: { stdout: "", stderr: "boom" } }
            : { result: { stdout: "ok", stderr: "", interrupted: false } },
    );

    await $.turn.start({ turnId: "n3", text: "implement the helper" });
    await runStep($, { turnId: "n3", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });
    await $.tool.call({ tool: "Bash", command: "fail-1" });
    await runStep($, { turnId: "n3", index: 1, model: "claude-opus-5-5", effort: "xhigh", messageCount: 3 });
    await $.tool.call({ tool: "Bash", command: "ok-1" });
    await runStep($, { turnId: "n3", index: 2, model: "claude-opus-5-5", effort: "xhigh", messageCount: 5 });
    await $.tool.call({ tool: "Bash", command: "fail-2" });
    await runStep($, { turnId: "n3", index: 3, model: "claude-opus-5-5", effort: "xhigh", messageCount: 7 });
    await $.tool.call({ tool: "Bash", command: "ok-2" });
    await runStep($, { turnId: "n3", index: 4, model: "claude-opus-5-5", effort: "xhigh", messageCount: 9 });
    await $.tool.call({ tool: "Bash", command: "fail-3" });
    await runStep($, { turnId: "n3", index: 5, model: "claude-opus-5-5", effort: "xhigh", messageCount: 11 });
    await $.turn.complete({ turnId: "n3", answer: "done", durationMs: 100, isAborted: false, reason: "answer" });

    await $.turn.start({
        turnId: "n4",
        text: "This session is being continued from a previous conversation that ran out of context.",
    });
    await runStep($, { turnId: "n4", index: 0, model: "claude-opus-5-5", effort: "xhigh", messageCount: 1 });

    expect(world.prompts.length).toBe(1);
    expect(world.steps.map((step) => step.effort)).toEqual([
        "medium",
        "medium",
        "medium",
        "medium",
        "medium",
        "xhigh",
        "medium",
    ]);
});
