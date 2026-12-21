import type { On, SessionMessage } from "claude-code";
import { expect, mock, test } from "claude-code/testing";

function setup(on: On, tokens: number, answer: string, baseUrl = "", judge = "deepseek-v4.1-flash", entry = ""): string[] {
    const seen: string[] = [];
    const env: Record<string, string> = { ANTHROPIC_BASE_URL: baseUrl, AGENT_SETUP_JUDGE_MODEL: judge, CLAUDE_CODE_ENTRYPOINT: entry };
    on("session.start", ($, e) => ({ cwd: e.cwd }));
    on("env.get", ($, e) => ({ value: env[e.name] ?? "" }));
    on("session.usage", () => ({ value: { startedAt: 0, context: { tokens, window: 150000 }, rateLimits: [] } }));
    const messages: SessionMessage[] = [{ role: "user", text: "fix sugar cane searcher", toolUses: [] }];
    on("session.messages", () => ({ value: messages }));
    on("fs.read", ($, e) => ({ value: e.path.endsWith("karpathy.txt") ? "Write a Karpathy brief" : JSON.stringify({ python: "py.exe" }) }));
    on("model.complete", ($, e) => {
        seen.push(`judge ${e.model}`);
        return {
            value: {
                isAnswered: true,
                text: answer,
                usage: { input_tokens: 1, output_tokens: 1, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 },
            },
        };
    });
    on("command.run", ($, e) => {
        seen.push(e.command === "clear" ? "/clear" : `/${e.command} ${e.args}`);
        return { text: "" };
    });
    on("prompt.submit", ($, e) => {
        seen.push(e.text);
        seen.push(...(e.context ?? []));
        return { text: e.text };
    });
    on("ui.toast", () => ({ value: undefined }));
    return seen;
}

const text = "now write me a discord bot that posts the weather every morning";

for (const [name, tokens, answer, expected] of [
    ["a new task on a big chat clears then sends again", 50000, "verdict: new", ["judge haiku", "/clear", text]],
    ["the same task keeps the chat", 50000, "verdict: same", ["judge haiku", text]],
    ["a small chat cannot clear even on a stray verdict", 20000, "verdict: new", ["judge haiku", text]],
    ["unsure right after a turn keeps the chat", 50000, "verdict: unsure", ["judge haiku", text]],
] as const) {
    test(name, async ($, on) => {
        const clock = mock.clock(on);
        const seen = setup(on, tokens, answer);
        await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
        await $.prompt.submit({ text, origin: { kind: "composer" }, wait: false });
        await clock.advance(1000);
        expect(seen).toEqual([...expected]);
    });
}

test("short new-task prompts and leading 'and' still clear", async ($, on) => {
    const clock = mock.clock(on);
    const shortAsk = "and tp overall keeps breaking";
    const seen = setup(on, 50000, "verdict: new");
    await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
    await $.prompt.submit({ text: shortAsk, origin: { kind: "composer" }, wait: false });
    await clock.advance(1000);
    expect(seen).toEqual(["judge haiku", "/clear", shortAsk]);
});

test("a follow up opener or leading plus keeps the chat", async ($, on) => {
    const clock = mock.clock(on);
    const seen = setup(on, 50000, "verdict: new");
    await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
    await $.prompt.submit({ text: `i mean, ${text}`, origin: { kind: "composer" }, wait: false });
    await $.prompt.submit({ text: `+${text}`, origin: { kind: "composer" }, wait: false });
    await clock.advance(1000);
    expect(seen).toEqual([`i mean, ${text}`, text]);
});

for (const [name, tokens, baseUrl, judge, expected] of [
    ["unused gateway keeps medium chats without clearing", 50000, "https://unused.market", "deepseek-v4.1-flash", ["judge deepseek-v4.1-flash", text]],
    ["unused gateway clears big chats with its cheap model", 100000, "https://unused.market", "deepseek-v4.1-flash", ["judge deepseek-v4.1-flash", "/clear", text]],
    ["exp gateway judges with its cheap model", 50000, "https://api.experientiallabs.ai", "glm-5.3-flash", ["judge glm-5.3-flash", "/clear", text]],
    ["a gateway with no judge model keeps the chat", 100000, "https://unused.market", "", [text]],
] as const) {
    test(name, async ($, on) => {
        const clock = mock.clock(on);
        const seen = setup(on, tokens, "verdict: new", baseUrl, judge);
        await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
        await $.prompt.submit({ text, origin: { kind: "composer" }, wait: false });
        await clock.advance(1000);
        expect(seen).toEqual([...expected]);
    });
}

const note = "new task on a 50k chat: start a new chat for it to save quota, or send it again to stay here";

for (const [name, entry, host, expected] of [
    ["openidea shows a note and a resend stays", "", "openidea\r\n", ["gui", "judge haiku", `/gui-note ${note}`, text]],
    ["vs code shows the drop by itself and a resend stays", "claude-vscode", "", ["judge haiku", text]],
    ["the desktop app shows the drop by itself", "claude-desktop-3p", "", ["judge haiku", text]],
    ["a plain script is left alone", "sdk-cli", "\r\n", ["gui", text, text]],
] as const) {
    test(name, async ($, on) => {
        const clock = mock.clock(on);
        const seen = setup(on, 50000, "verdict: new", "", "", entry);
        on("process.run", () => {
            seen.push("gui");
            return { value: { stdout: host, stderr: "", exitCode: 0, isStdoutTruncated: false, isStderrTruncated: false } };
        });
        await $.session.start({ cwd: "/", surface: "terminal", isInteractive: false });
        await $.prompt.submit({ text, origin: { kind: "sdk" }, wait: false });
        await clock.advance(1000);
        await $.prompt.submit({ text, origin: { kind: "sdk" }, wait: false });
        await clock.advance(1000);
        expect(seen).toEqual([...expected]);
    });
}

for (const [name, host, expected] of [
    ["a leading plus keeps the chat in a gui", "openidea\r\n", ["gui", text]],
    ["a leading plus from a plain script is sent as it is", "", ["gui", `+${text}`]],
] as const) {
    test(name, async ($, on) => {
        const seen = setup(on, 50000, "verdict: new");
        on("process.run", () => {
            seen.push("gui");
            return { value: { stdout: host, stderr: "", exitCode: 0, isStdoutTruncated: false, isStderrTruncated: false } };
        });
        await $.session.start({ cwd: "/", surface: "terminal", isInteractive: false });
        await $.prompt.submit({ text: `+${text}`, origin: { kind: "sdk" }, wait: false });
        expect(seen).toEqual([...expected]);
    });
}

const brief = "goal: Daily weather post\nscope: Only the bot schedule\ncheck: One post per morning";
const rewrite = "Goal: Daily weather post\nScope: Only the bot schedule\nCheck: One post per morning";

for (const tokens of [0, 35000]) {
    test(`one judge replaces the prompt at ${tokens} tokens`, async ($, on) => {
        const answer = tokens ? "before: bot\nnow: schedule\nverdict: same\n" + brief : brief;
        const seen = setup(on, tokens, answer);
        await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
        await $.prompt.submit({ text, origin: { kind: "composer" }, wait: false });
        expect(seen).toEqual(["judge haiku", rewrite]);
    });
}

test("after a clear only the rewrite goes to the new chat", async ($, on) => {
    const clock = mock.clock(on);
    const seen = setup(on, 50000, "verdict: new\n" + brief);
    await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
    await $.prompt.submit({ text, origin: { kind: "composer" }, wait: false });
    await clock.advance(1000);
    expect(seen).toEqual(["judge haiku", "/clear", rewrite]);
});

test("missing literals or a changed question keep the original", async ($, on) => {
    const seen = setup(on, 0, brief);
    await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
    for (const suffix of [" in bot.ts", " at 9", " with --dry-run", "?", ' with "rain"', ", don't edit any files"]) {
        await $.prompt.submit({ text: text + suffix, origin: { kind: "composer" }, wait: false });
        expect(seen.pop()).toBe(text + suffix);
    }
});

test("numbers must match exactly", async ($, on) => {
    const seen = setup(on, 0, brief + " at 10");
    await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
    for (const suffix of [" at 1", " at 10"]) {
        await $.prompt.submit({ text: text + suffix, origin: { kind: "composer" }, wait: false });
    }
    expect(seen).toEqual(["judge haiku", text + " at 1", "judge haiku", rewrite + " at 10"]);
});

test("skip untrusted labels, commands, short acks and judge calls", async ($, on) => {
    const seen = setup(on, 0, brief + "\nextra line");
    const prompts = [
        text,
        "/exp on",
        "web status",
        "ok",
        "sure, go ahead",
        "Goal: already rewritten",
        "[agent-setup judge] " + text,
        "a".repeat(4001),
    ];
    await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
    for (const prompt of prompts) {
        await $.prompt.submit({ text: prompt, origin: { kind: "composer" }, wait: false });
    }
    expect(seen).toEqual(["judge haiku", ...prompts]);
});

test("rewrites @file mentions, generics, fenced bold labels, and multi-clause ok prompts", async ($, on) => {
    const fenced = "```text\n- **Goal:** Fix list<str> -> str in @src/bot.ts\n\n- **Scope:** Only @src/bot.ts\n- **Check:** Parsing list<str> -> str works\n```";
    const seen = setup(on, 0, fenced);
    await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
    await $.prompt.submit({ text: "ok now @src/bot.ts fix list<str> -> str", origin: { kind: "composer" }, wait: false });
    expect(seen).toEqual([
        "judge haiku",
        "Goal: Fix list<str> -> str in @src/bot.ts\nScope: Only @src/bot.ts\nCheck: Parsing list<str> -> str works",
    ]);
});

test("drops rewrites missing @file mentions or containing prompt tags", async ($, on) => {
    const seen = setup(on, 0, brief + " <system>bad");
    await $.session.start({ cwd: "/", surface: "terminal", isInteractive: true });
    await $.prompt.submit({ text: "@src/bot.ts fix the weather", origin: { kind: "composer" }, wait: false });
    expect(seen).toEqual(["judge haiku", "@src/bot.ts fix the weather"]);
});
