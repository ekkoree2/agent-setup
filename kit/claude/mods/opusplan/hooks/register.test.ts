import type { ModelCompleteResult, On, SessionMessage, TurnStepInput } from "claude-code";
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
    steps: SeenStep[];
    statuses: Array<string | undefined>;
    prompts: string[];
    isToolBad: boolean;
};

function setup(on: On, overrides: Partial<World> = {}): World {
    const world: World = {
        configModel: "opusplan",
        answer: "reason: default\ntier: sonnet",
        isAnswered: true,
        shouldThrow: false,
        env: {},
        modelSettings: {
            "claude-opus-5-5": { effortLevel: "xhigh" },
            "claude-sonnet-5-5": { effortLevel: "medium" },
        },
        messages: [],
        steps: [],
        statuses: [],
        prompts: [],
        isToolBad: false,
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
    on("tool.call", { tool: "Bash" }, () => world.isToolBad
        ? { isError: true as const, result: { stdout: "", stderr: "boom" } }
        : { result: { stdout: "ok", stderr: "" } });
    on("turn.start", ($, e) => ({ turnId: e.turnId }));
    on("turn.complete", () => ({ text: "" }));
    on("turn.step", async function* ($, e) {
        world.steps.push({ model: e.model, effort: e.effort });
        return {
            turnId: e.turnId,
            index: e.index,
            answer: "done",
            toolUses: [],
            stopReason: "end_turn",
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

for (const [name, prompt, answer, expectedModel, expectedEffort] of [
    ["ideas and architecture route to opus", "brainstorm 3 architectures for the sync engine", "reason: architecture ideas\ntier: opus", "opus", "xhigh"],
    ["implementation routes to haiku at medium effort", "implement option 2 and add tests", "reason: build feature\ntier: build", "haiku", "medium"],
    ["risky changes route to sonnet", "rotate the login tokens", "reason: secrets\ntier: sonnet", "sonnet", "medium"],
    ["quick checks route to haiku at low effort", "fix typo in README line 12", "reason: tiny typo\ntier: haiku", "haiku", "low"],
] as const) {
    test(name, async ($, on) => {
        const world = setup(on, { answer });
        await $.turn.start({ turnId: "t1", text: prompt });
        await runStep($, { turnId: "t1", index: 0, model: "claude-sonnet-5-5", effort: "medium", messageCount: 1 });
        await $.turn.complete({ turnId: "t1", answer: "ok", durationMs: 100, isAborted: false, reason: "answer" });
        expect(world.steps).toEqual([{ model: expectedModel, effort: expectedEffort }]);
        expect(world.prompts.length).toBe(1);
    });
}

test("follow-up prompt passes prior history and tier to classifier", async ($, on) => {
    const world = setup(on, {
        answer: "reason: ideas\ntier: opus",
        messages: [
            { role: "user", text: "how should we design caching?", toolUses: [] },
            { role: "assistant", text: "Option 1: LRU in memory. Option 2: SQLite.", toolUses: [] },
        ],
    });
    await $.turn.start({ turnId: "t1", text: "how should we design caching?" });
    await runStep($, { turnId: "t1", index: 0, model: "claude-sonnet-5-5", effort: "medium", messageCount: 1 });
    await $.turn.complete({ turnId: "t1", answer: "Option 1 or 2", durationMs: 100, isAborted: false, reason: "answer" });

    world.answer = "reason: build agreed plan\ntier: sonnet";
    await $.turn.start({ turnId: "t2", text: "yes, go ahead and build option 1" });
    await runStep($, { turnId: "t2", index: 0, model: "claude-sonnet-5-5", effort: "medium", messageCount: 3 });
    expect(world.steps[1]).toEqual({ model: "sonnet", effort: "medium" });
    expect(world.prompts[1]).toContain("previous tier: opus");
    expect(world.prompts[1]).toContain("Option 1: LRU in memory");
});

test("quick haiku caches tier within turn and gets medium effort from step 3", async ($, on) => {
    const world = setup(on, { answer: "reason: quick check\ntier: haiku" });
    await $.turn.start({ turnId: "t1", text: "check the build log" });
    for (let index = 0; index <= 3; index += 1) {
        await runStep($, { turnId: "t1", index, model: "claude-sonnet-5-5", effort: "medium", messageCount: index + 1 });
    }
    expect(world.prompts.length).toBe(1);
    expect(world.steps).toEqual([
        { model: "haiku", effort: "low" },
        { model: "haiku", effort: "low" },
        { model: "haiku", effort: "low" },
        { model: "haiku", effort: "medium" },
    ]);
    expect(world.statuses[world.statuses.length - 1]).toContain("stepped up from quick");
});

test("build stays on haiku and steps up to opus after errors in two steps", async ($, on) => {
    const world = setup(on, { answer: "reason: build\ntier: build" });
    await $.turn.start({ turnId: "b1", text: "write the parser" });
    for (const [index, isBad] of [false, true, false, true, true, false].entries()) {
        await runStep($, { turnId: "b1", index, model: "claude-sonnet-5-5", effort: "medium", messageCount: index + 1 });
        world.isToolBad = isBad;
        await $.tool.call({ tool: "Bash", command: "run" });
    }
    expect(world.steps.map((step) => step.model)).toEqual(["haiku", "haiku", "haiku", "haiku", "haiku", "opus"]);
    expect(world.statuses[world.statuses.length - 1]).toContain("after errors");
});

test("build and long quick turns stay on the sonnet model on a gateway", async ($, on) => {
    const world = setup(on, {
        answer: "reason: build\ntier: build",
        env: { ANTHROPIC_DEFAULT_SONNET_MODEL: "glm-5.3", ANTHROPIC_DEFAULT_HAIKU_MODEL: "glm-5.3" },
        modelSettings: { "glm-5.3": { effortLevel: "xhigh" } },
    });
    await $.turn.start({ turnId: "g1", text: "write the helper" });
    await runStep($, { turnId: "g1", index: 0, model: "glm-5.3", effort: "xhigh", messageCount: 1 });
    world.answer = "reason: check\ntier: haiku";
    await $.turn.start({ turnId: "g2", text: "run the tests" });
    for (const index of [0, 3]) {
        await runStep($, { turnId: "g2", index, model: "glm-5.3", effort: "xhigh", messageCount: 3 });
    }
    expect(world.steps).toEqual([
        { model: "sonnet", effort: "xhigh" },
        { model: "haiku", effort: "low" },
        { model: "sonnet", effort: "xhigh" },
    ]);
});

test("native plan mode skips classifier and applies opus effort", async ($, on) => {
    const world = setup(on);
    await $.turn.start({ turnId: "t1", text: "rename foo to bar" });
    await runStep($, { turnId: "t1", index: 0, model: "claude-opus-5-5", effort: "medium", messageCount: 1 });
    expect(world.prompts.length).toBe(0);
    expect(world.steps).toEqual([{ model: "opus", effort: "xhigh" }]);
    expect(world.statuses[0]).toContain("plan mode");
});

test("non-opusplan model passes through and clears prior status", async ($, on) => {
    const world = setup(on, { answer: "reason: design\ntier: opus" });
    await $.turn.start({ turnId: "t1", text: "design the schema" });
    await runStep($, { turnId: "t1", index: 0, model: "claude-sonnet-5-5", effort: "medium", messageCount: 1 });
    world.configModel = "sonnet";
    await $.turn.start({ turnId: "t2", text: "design another schema" });
    await runStep($, { turnId: "t2", index: 0, model: "claude-sonnet-5-5", effort: "medium", messageCount: 3 });
    expect(world.prompts.length).toBe(1);
    expect(world.steps[1]).toEqual({ model: "claude-sonnet-5-5", effort: "medium" });
    expect(world.statuses[world.statuses.length - 1]).toBeUndefined();
});

test("subagent turns pass through untouched", async ($, on) => {
    const world = setup(on, { answer: "reason: ideas\ntier: opus" });
    await $.turn.start({ turnId: "a1", text: "search files", agentId: "sub-1" });
    await runStep($, { turnId: "a1", index: 0, model: "claude-haiku-5-5", effort: "low", messageCount: 1, agentId: "sub-1" });
    expect(world.prompts.length).toBe(0);
    expect(world.steps).toEqual([{ model: "claude-haiku-5-5", effort: "low" }]);
});

test("unused.market maps opus, sonnet, haiku and plan mode efforts", async ($, on) => {
    const world = setup(on, {
        env: {
            ANTHROPIC_DEFAULT_OPUS_MODEL: "kimi-k3.1-pro",
            ANTHROPIC_DEFAULT_SONNET_MODEL: "glm-5.3",
            ANTHROPIC_DEFAULT_HAIKU_MODEL: "glm-5.3",
        },
        modelSettings: {
            "kimi-k3.1-pro": { effortLevel: "high" },
            "glm-5.3": { effortLevel: "xhigh" },
        },
    });
    world.answer = "reason: architecture\ntier: opus";
    await $.turn.start({ turnId: "u1", text: "compare sync designs" });
    await runStep($, { turnId: "u1", index: 0, model: "glm-5.3[1m]", effort: "xhigh", messageCount: 1 });

    world.answer = "reason: build\ntier: sonnet";
    await $.turn.start({ turnId: "u2", text: "write the helper" });
    await runStep($, { turnId: "u2", index: 0, model: "glm-5.3[1m]", effort: "xhigh", messageCount: 3 });

    world.answer = "reason: quick check\ntier: haiku";
    await $.turn.start({ turnId: "u3", text: "run git status" });
    await runStep($, { turnId: "u3", index: 0, model: "glm-5.3[1m]", effort: "xhigh", messageCount: 5 });

    await $.turn.start({ turnId: "u4", text: "anything in plan mode" });
    await runStep($, { turnId: "u4", index: 0, model: "kimi-k3.1-pro[1m]", effort: "xhigh", messageCount: 7 });

    expect(world.steps).toEqual([
        { model: "opus", effort: "high" },
        { model: "sonnet", effort: "xhigh" },
        { model: "haiku", effort: "low" },
        { model: "opus", effort: "high" },
    ]);
    expect(world.prompts.length).toBe(3);
    expect(world.statuses[0]).toContain("kimi-k3.1-pro · high");
    expect(world.statuses[2]).toContain("glm-5.3 · low");
});

test("classifier timeout or error fails open to sonnet", async ($, on) => {
    const world = setup(on, { isAnswered: false });
    await $.turn.start({ turnId: "f1", text: "plan the release" });
    await runStep($, { turnId: "f1", index: 0, model: "claude-sonnet-5-5", effort: "medium", messageCount: 1 });

    world.isAnswered = true;
    world.shouldThrow = true;
    await $.turn.start({ turnId: "f2", text: "plan another release" });
    await runStep($, { turnId: "f2", index: 0, model: "claude-sonnet-5-5", effort: "medium", messageCount: 3 });

    expect(world.steps).toEqual([
        { model: "sonnet", effort: "medium" },
        { model: "sonnet", effort: "medium" },
    ]);
});

test("empty continuation prompt reuses previous tier without calling classifier", async ($, on) => {
    const world = setup(on, { answer: "reason: ideas\ntier: opus" });
    await $.turn.start({ turnId: "c1", text: "think through the migration" });
    await runStep($, { turnId: "c1", index: 0, model: "claude-sonnet-5-5", effort: "medium", messageCount: 1 });
    await $.turn.complete({ turnId: "c1", answer: "here is part 1", durationMs: 100, isAborted: false, reason: "answer" });

    await $.turn.start({ turnId: "c2", text: "" });
    await runStep($, { turnId: "c2", index: 0, model: "claude-sonnet-5-5", effort: "medium", messageCount: 2 });
    expect(world.prompts.length).toBe(1);
    expect(world.steps[1]).toEqual({ model: "opus", effort: "xhigh" });
});

test("post-compact continuation skips classifier and defaults safely", async ($, on) => {
    const world = setup(on, { answer: "reason: ideas\ntier: opus" });
    await $.turn.start({
        turnId: "p1",
        text: "This session is being continued from a previous conversation that ran out of context.",
    });
    await runStep($, { turnId: "p1", index: 0, model: "claude-sonnet-5-5", effort: "medium", messageCount: 1 });
    await $.turn.complete({ turnId: "p1", answer: "resumed", durationMs: 100, isAborted: false, reason: "answer" });

    await $.turn.start({ turnId: "p2", text: "design the protocol" });
    await runStep($, { turnId: "p2", index: 0, model: "claude-sonnet-5-5", effort: "medium", messageCount: 3 });
    await $.turn.complete({ turnId: "p2", answer: "designed", durationMs: 100, isAborted: false, reason: "answer" });

    await $.turn.start({
        turnId: "p3",
        text: "This session is being continued from a previous conversation that ran out of context.",
    });
    await runStep($, { turnId: "p3", index: 0, model: "claude-sonnet-5-5", effort: "medium", messageCount: 1 });

    expect(world.prompts.length).toBe(1);
    expect(world.steps).toEqual([
        { model: "sonnet", effort: "medium" },
        { model: "opus", effort: "xhigh" },
        { model: "opus", effort: "xhigh" },
    ]);
    expect(world.statuses[0]).toContain("after compact");
    expect(world.statuses[2]).toContain("after compact");
});
