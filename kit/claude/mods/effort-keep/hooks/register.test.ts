import type { On, TurnStepInput } from "claude-code";
import type { Engine } from "claude-code/testing";
import { expect, test } from "claude-code/testing";

type SeenStep = { model: string; effort: TurnStepInput["effort"] };

type World = {
    configModel: string;
    env: Record<string, string>;
    settings: Record<string, unknown>;
    shouldThrow: boolean;
    writes: string[];
    toasts: string[];
    steps: SeenStep[];
};

function setup(on: On, overrides: Partial<World> = {}): World {
    const world: World = {
        configModel: "glm-5.3",
        env: { USERPROFILE: "C:/home", ANTHROPIC_BASE_URL: "https://unused.market" },
        settings: { modelSettings: { "glm-5.3": { effortLevel: "xhigh" } } },
        shouldThrow: false,
        writes: [],
        toasts: [],
        steps: [],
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
    on("fs.read", () => {
        if (world.shouldThrow) {
            throw new Error("no settings");
        }
        return { value: JSON.stringify(world.settings) };
    });
    on("fs.write", ($, e) => {
        world.writes.push(e.text);
        world.settings = JSON.parse(e.text) as Record<string, unknown>;
        return { value: undefined };
    });
    on("ui.toast", ($, e) => {
        world.toasts.push(e.text);
        return { value: undefined };
    });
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

test("a changed effort is saved to settings", async ($, on) => {
    const world = setup(on, { settings: { modelSettings: { "glm-5.3": { effortLevel: "low" } } } });
    await $.turn.start({ turnId: "t1", text: "build it" });
    await runStep($, { turnId: "t1", index: 0, model: "glm-5.3", effort: "max", messageCount: 1 });
    await runStep($, { turnId: "t1", index: 1, model: "glm-5.3", effort: "max", messageCount: 1 });
    expect(world.writes.length).toBe(1);
    expect(world.settings.modelSettings).toEqual({ "glm-5.3": { effortLevel: "xhigh" } });
    expect(world.toasts[0]).toContain("max is session-only");
    expect(world.toasts[0]).toContain("xhigh saved for glm-5.3");
    expect(world.steps).toEqual([
        { model: "glm-5.3", effort: "max" },
        { model: "glm-5.3", effort: "max" },
    ]);
});

test("the same effort writes nothing", async ($, on) => {
    const world = setup(on);
    await $.turn.start({ turnId: "t1", text: "build it" });
    await runStep($, { turnId: "t1", index: 0, model: "glm-5.3", effort: "xhigh", messageCount: 1 });
    await runStep($, { turnId: "t1", index: 1, model: "glm-5.3", effort: "xhigh", messageCount: 1 });
    expect(world.writes.length).toBe(0);
    expect(world.toasts.length).toBe(0);
});

test("a model without an entry gets one", async ($, on) => {
    const world = setup(on, { settings: {} });
    await $.turn.start({ turnId: "t1", text: "build it" });
    await runStep($, { turnId: "t1", index: 0, model: "kimi-k3.1-pro", effort: "max", messageCount: 1 });
    expect(world.settings.modelSettings).toEqual({ "kimi-k3.1-pro": { effortLevel: "xhigh" } });
});

test("a variant model name saves under the base name", async ($, on) => {
    const world = setup(on);
    await $.turn.start({ turnId: "t1", text: "build it" });
    await runStep($, { turnId: "t1", index: 0, model: "glm-5.3[1m]", effort: "max", messageCount: 1 });
    expect(world.settings.modelSettings).toEqual({ "glm-5.3": { effortLevel: "xhigh" } });
});

test("own login and opusplan step aside", async ($, on) => {
    const world = setup(on, { env: { USERPROFILE: "C:/home" } });
    await $.turn.start({ turnId: "t1", text: "build it" });
    await runStep($, { turnId: "t1", index: 0, model: "glm-5.3", effort: "max", messageCount: 1 });
    world.env.ANTHROPIC_BASE_URL = "https://unused.market";
    world.configModel = "opusplan";
    await $.turn.start({ turnId: "t2", text: "build it again" });
    await runStep($, { turnId: "t2", index: 0, model: "glm-5.3", effort: "max", messageCount: 3 });
    expect(world.writes.length).toBe(0);
    expect(world.steps).toHaveLength(2);
});

test("an env effort override steps aside", async ($, on) => {
    const world = setup(on, { env: { USERPROFILE: "C:/home", ANTHROPIC_BASE_URL: "https://unused.market", CLAUDE_CODE_EFFORT_LEVEL: "max" } });
    await $.turn.start({ turnId: "t1", text: "build it" });
    await runStep($, { turnId: "t1", index: 0, model: "glm-5.3", effort: "max", messageCount: 1 });
    expect(world.writes.length).toBe(0);
});

test("subagent turns pass through untouched", async ($, on) => {
    const world = setup(on);
    await $.turn.start({ turnId: "a1", text: "search files", agentId: "sub-1" });
    await runStep($, { turnId: "a1", index: 0, model: "glm-5.3", effort: "max", messageCount: 1, agentId: "sub-1" });
    expect(world.writes.length).toBe(0);
    expect(world.steps).toEqual([{ model: "glm-5.3", effort: "max" }]);
});

test("an unreadable settings file changes nothing", async ($, on) => {
    const world = setup(on, { shouldThrow: true });
    await $.turn.start({ turnId: "t1", text: "build it" });
    await runStep($, { turnId: "t1", index: 0, model: "glm-5.3", effort: "max", messageCount: 1 });
    expect(world.writes.length).toBe(0);
    expect(world.steps).toEqual([{ model: "glm-5.3", effort: "max" }]);
});

test("an effort the model does not send is skipped", async ($, on) => {
    const world = setup(on);
    await $.turn.start({ turnId: "t1", text: "build it" });
    await runStep($, { turnId: "t1", index: 0, model: "glm-5.3", effort: undefined, messageCount: 1 });
    expect(world.writes.length).toBe(0);
});
