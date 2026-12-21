import type { FsStat, On } from "claude-code";
import type { Engine } from "claude-code/testing";
import { expect, test } from "claude-code/testing";

function setUsage(on: On, tokens: number): void {
    on("session.usage", () => ({ value: { startedAt: 0, context: { tokens, window: 200000 }, rateLimits: [] } }));
    on("env.get", () => ({ value: "" }));
}

function setRead(on: On, limits: (number | undefined)[], totalLines = 900, lineText = "x"): void {
    on("tool.call", { tool: "Read" }, ($, e) => {
        limits.push(e.limit);
        const start = e.offset ?? 1;
        const left = Math.max(0, totalLines - start + 1);
        const shown = e.limit !== undefined ? Math.min(e.limit, left) : left;
        const content = Array.from({ length: shown }, () => lineText).join("\n");
        return {
            result: {
                type: "text" as const,
                file: { filePath: e.file_path, content, numLines: shown, startLine: start, totalLines },
            },
        };
    });
}

function setStat(on: On, getFileStat: (path: string) => FsStat): void {
    on("fs.stat", ($, e) => ({ value: getFileStat(e.path) }));
}

for (const host of ["terminal", "openidea"]) {
    test(`${host} defers less common built-in tools and keeps core tools eager`, async ($, on) => {
        setUsage(on, 20000);
        on("tool.describe", ($, e) => ({ description: e.description, isDeferred: e.isDeferred }));
        const engine = { plugin: "engine", tier: "core" as const };
        const plugin = { plugin: "my-mod", tier: "user" as const };
        await startChat($, on, host, host === "terminal");
        for (const tool of ["Workflow", "ScheduleWakeup", "SendFeedback", "ReportFindings", "ListAgents", "AskUserQuestion"]) {
            const res = await $.tool.describe({ tool, description: "desc", provider: engine });
            expect(res.isDeferred).toBe(true);
        }
        for (const tool of ["Read", "Bash", "Edit", "Grep", "Glob"]) {
            const res = await $.tool.describe({ tool, description: "desc", provider: engine });
            expect(res.isDeferred).toBeUndefined();
        }
        for (const tool of ["Agent", "Skill"]) {
            const res = await $.tool.describe({ tool, description: "desc", provider: engine });
            expect(res.isDeferred).toBe(host === "openidea" ? true : undefined);
        }
        for (const tool of ["Workflow", "Agent", "Skill"]) {
            const custom = await $.tool.describe({ tool, description: "desc", provider: plugin });
            expect(custom.isDeferred).toBeUndefined();
        }
    });
}

test("hides unused built-in agents and respects advisorModel and resume", async ($, on) => {
    let advisorModel = "";
    on("settings.read", () => ({ value: { advisorModel } }));
    on("agent.offer", () => ({ isOffered: true }));
    const engine = { plugin: "engine", tier: "core" as const };

    for (const agent of ["statusline-setup", "claude", "Plan", "claude-code-guide", "advisor"]) {
        const res = await $.agent.offer({ agent, description: "d", source: "built-in", provider: engine });
        expect(res.isOffered).toBe(false);
    }
    for (const agent of ["Explore", "general-purpose", "web-fetch"]) {
        const res = await $.agent.offer({ agent, description: "d", source: "built-in", provider: engine });
        expect(res.isOffered).toBe(true);
    }
    const resumed = await $.agent.offer({ agent: "Plan", description: "d", source: "built-in", provider: engine, agentId: "a-1" });
    expect(resumed.isOffered).toBe(true);

    advisorModel = "opus";
    const enabledAdvisor = await $.agent.offer({ agent: "advisor", description: "d", source: "built-in", provider: engine });
    expect(enabledAdvisor.isOffered).toBe(true);
});

test("strips user-invocable-only skills from skill_listing", async ($, on) => {
    on("settings.read", () => ({
        value: {
            skillOverrides: {
                "token-optimizer:quick": "user-invocable-only",
                "token-optimizer:health": "disabled",
            },
        },
    }));
    on("prompt.attachment", ($, e) => ({ text: e.text }));
    const listing = [
        "- token-optimizer:quick: Fast check",
        "- token-optimizer:health: Zombie check",
        "- plugin-authoring: Make a mod",
    ].join("\n");
    const kept = await $.prompt.attachment({ type: "skill_listing", text: listing, origin: { kind: "engine" } });
    expect(kept.text).toBe("- plugin-authoring: Make a mod");

    const allHidden = await $.prompt.attachment({
        type: "skill_listing",
        text: "- token-optimizer:quick: Fast check",
        origin: { kind: "engine" },
    });
    expect(allHidden.text).toBeNull();
});

test("a small chat reads normal files whole and caps giant files at 120 lines", async ($, on) => {
    const limits: (number | undefined)[] = [];
    let totalLines = 150;
    setUsage(on, 20000);
    on("tool.call", { tool: "Read" }, ($, e) => {
        limits.push(e.limit);
        const start = e.offset ?? 1;
        const left = Math.max(0, totalLines - start + 1);
        const shown = e.limit !== undefined ? Math.min(e.limit, left) : left;
        return {
            result: {
                type: "text" as const,
                file: { filePath: e.file_path, content: Array(shown).fill("x").join("\n"), numLines: shown, startLine: start, totalLines },
            },
        };
    });
    const normal = await $.tool.call({ tool: "Read", file_path: "/repo/normal.ts" });
    expect(limits).toEqual([220]);
    expect(normal.context ?? []).toEqual([]);

    totalLines = 1200;
    const giant = await $.tool.call({ tool: "Read", file_path: "/repo/giant.ts" });
    expect(limits).toEqual([220, 220]);
    expect((giant.result as { file: { numLines: number } }).file.numLines).toBe(120);
    expect((giant.context ?? []).join(" ")).toContain("offset 121");
});

test("a full chat reads 80 lines and caps offset-only reads too", async ($, on) => {
    const limits: (number | undefined)[] = [];
    setUsage(on, 170000);
    setRead(on, limits, 900);
    const first = await $.tool.call({ tool: "Read", file_path: "/repo/big.ts" });
    expect(limits).toEqual([180]);
    expect((first.context ?? []).join(" ")).toContain("offset 81");

    const second = await $.tool.call({ tool: "Read", file_path: "/repo/big.ts", offset: 81 });
    expect(limits).toEqual([180, 180]);
    expect((second.context ?? []).join(" ")).toContain("offset 161");
});

test("a file a bit over the limit stays whole and a too big read falls back to the plain limit", async ($, on) => {
    const limits: (number | undefined)[] = [];
    setUsage(on, 170000);
    on("tool.call", { tool: "Read" }, ($, e) => {
        limits.push(e.limit);
        if (e.file_path === "/repo/wide.ts" && (e.limit ?? 0) > 80) {
            return { result: "file is too big", isError: true };
        }
        const totalLines = e.file_path === "/repo/wide.ts" ? 900 : 175;
        const shown = Math.min(e.limit ?? totalLines, totalLines);
        return {
            result: {
                type: "text" as const,
                file: { filePath: e.file_path, content: Array(shown).fill("x").join("\n"), numLines: shown, startLine: 1, totalLines },
            },
        };
    });
    const near = await $.tool.call({ tool: "Read", file_path: "/repo/near.ts" });
    expect((near.result as { file: { numLines: number } }).file.numLines).toBe(175);
    expect(near.context ?? []).toEqual([]);
    const wide = await $.tool.call({ tool: "Read", file_path: "/repo/wide.ts" });
    expect(limits).toEqual([180, 180, 80]);
    expect((wide.context ?? []).join(" ")).toContain("offset 81");
});

test("explicit small limits pass through while huge limits clamp unless allow_large", async ($, on) => {
    const limits: (number | undefined)[] = [];
    setUsage(on, 170000);
    setRead(on, limits, 2000);
    await $.tool.call({ tool: "Read", file_path: "/repo/big.ts", offset: 10, limit: 40 });
    await $.tool.call({ tool: "Read", file_path: "/repo/big.ts", offset: 1, limit: 2000 });
    await $.tool.call({ tool: "Read", file_path: "/repo/big.ts", offset: 1, limit: 2000, allow_large: true });
    expect(limits).toEqual([40, 300, 2000]);
});

test("trims wide minified reads that exceed char cap", async ($, on) => {
    const limits: (number | undefined)[] = [];
    setUsage(on, 170000);
    setRead(on, limits, 100, "a".repeat(2000));
    const ran = await $.tool.call({ tool: "Read", file_path: "/repo/min.js" });
    const file = (ran.result as { file: { content: string } }).file;
    expect(file.content.length <= 6000).toBe(true);
    expect((ran.context ?? []).join(" ")).toContain("context-fit:");
});

test("keeps unchanged ranges through compact, allows retry, and resets on edit or stat change", async ($, on) => {
    const limits: (number | undefined)[] = [];
    let mtimeMs = 1000;
    setUsage(on, 20000);
    setRead(on, limits, 300);
    setStat(on, () => ({ kind: "file", size: 5000, mtimeMs, isLink: false }));
    on("tool.call", { tool: "Edit" }, ($, e) => ({
        result: { filePath: e.file_path, oldString: e.old_string, newString: e.new_string, originalFile: null, structuredPatch: [], userModified: false, replaceAll: false },
    }));
    on("session.compact", ($, e) => ({ messages: e.messages }));

    await $.tool.call({ tool: "Read", file_path: "C:\\repo\\Foo.java" });
    expect(limits.length).toBe(1);

    const dup = await $.tool.call({ tool: "Read", file_path: "c:/repo/foo.java", offset: 20, limit: 100 });
    expect(limits.length).toBe(1);
    expect((dup.context ?? []).join(" ")).toContain("unchanged and already in this chat");

    await $.tool.call({ tool: "Read", file_path: "c:/repo/foo.java", offset: 20, limit: 100 });
    expect(limits.length).toBe(2);

    await $.tool.call({ tool: "Edit", file_path: "C:\\repo\\Foo.java", old_string: "a", new_string: "b" });
    await $.tool.call({ tool: "Read", file_path: "C:\\repo\\Foo.java" });
    expect(limits.length).toBe(3);

    mtimeMs = 2000;
    await $.tool.call({ tool: "Read", file_path: "C:\\repo\\Foo.java" });
    expect(limits.length).toBe(4);

    await $.session.compact({ trigger: "auto", messages: [{ role: "user", text: "summary", toolUses: [] }] });
    const repeat = await $.tool.call({ tool: "Read", file_path: "C:\\repo\\Foo.java" });
    expect(limits.length).toBe(4);
    expect(repeat.context?.join(" ")).toContain("lines 1-120");
    expect(repeat.context?.join(" ")).toContain("summary");
    await $.tool.call({ tool: "Read", file_path: "C:\\repo\\Foo.java" });
    expect(limits.length).toBe(5);
    await $.tool.call({ tool: "Read", file_path: "C:\\repo\\Foo.java", offset: 121, limit: 80 });
    expect(limits.length).toBe(6);
    await $.session.compact({ trigger: "auto", messages: [{ role: "user", text: "summary", toolUses: [] }] });
    await $.tool.call({ tool: "Read", file_path: "C:\\repo\\Foo.java", offset: 80, limit: 100 });
    expect(limits.length).toBe(6);
    await $.tool.call({ tool: "Read", file_path: "C:\\repo\\Foo.java", offset: 80, limit: 5 });
    expect(limits.length).toBe(7);
    mtimeMs = 3000;
    await $.tool.call({ tool: "Read", file_path: "C:\\repo\\Foo.java" });
    expect(limits.length).toBe(8);
});

test("scales Grep head_limit and trims oversized content", async ($, on) => {
    const seenLimits: (number | undefined)[] = [];
    setUsage(on, 170000);
    on("tool.call", { tool: "Grep" }, ($, e) => {
        seenLimits.push(e.head_limit);
        return {
            result: {
                mode: e.output_mode ?? "files_with_matches",
                numFiles: 5,
                filenames: ["a.ts"],
                content: "match line ".repeat(500),
                numLines: e.head_limit ?? 50,
            },
        };
    });
    const ran = await $.tool.call({ tool: "Grep", pattern: "foo", output_mode: "content" });
    expect(seenLimits).toEqual([30]);
    const content = (ran.result as { content?: string }).content ?? "";
    expect(content.length < 3000).toBe(true);
    expect((ran.context ?? []).join(" ")).toContain("Grep output was capped");

    await $.tool.call({ tool: "Grep", pattern: "foo", output_mode: "content", head_limit: 500 });
    expect(seenLimits).toEqual([30, 60]);
});

const noisy = [...Array.from({ length: 400 }, (_, idx) => `line ${idx} all good here`), "ERROR: sugar cane searcher broke", ...Array.from({ length: 400 }, (_, idx) => `tail ${idx} all good here`)].join("\n");
const modest = Array.from({ length: 120 }, (_, idx) => `ok line ${idx} status fine`).join("\n");

function setBash(on: On, text: string, isError: boolean): void {
    on("tool.call", { tool: "Bash" }, () =>
        isError
            ? { isError: true as const, result: { stdout: text, stderr: "" } }
            : { result: { stdout: text, stderr: "", interrupted: false, rawOutputPath: "/tmp/full.txt" } },
    );
}

async function startChat($: Engine, on: On, host = "openidea", isInteractive = false): Promise<number> {
    let runs = 0;
    on("session.start", ($, e) => ({ cwd: e.cwd }));
    on("fs.read", () => ({ value: JSON.stringify({ python: "py.exe" }) }));
    on("process.run", () => {
        runs += 1;
        if (host === "fail") {
            throw new Error("no setup");
        }
        return { value: { exitCode: 0, stdout: `${host}\r\n`, stderr: "", isStdoutTruncated: false, isStderrTruncated: false } };
    });
    on("turn.step", async function* ($, e) {
        return { turnId: e.turnId, index: e.index, answer: "", toolUses: [], stopReason: "tool_use", usage: null };
    });
    await $.session.start({ cwd: "/", surface: isInteractive ? "terminal" : null, isInteractive });
    return runs;
}

async function runStep($: Engine, index: number, agentId?: string): Promise<void> {
    const stream = $.turn.step({ turnId: "t", index, model: "opus", messageCount: 1, ...(agentId ? { agentId } : {}) });
    for await (const chunk of stream) {
        void chunk;
    }
    await stream.result;
}

async function getOutput($: Engine): Promise<string> {
    const ran = await $.tool.call({ tool: "Bash", command: "npm test" });
    return (ran.result as { stdout: string }).stdout;
}

for (const [name, host, isInteractive] of [
    ["a terminal skips the host check", "openidea", true],
    ["other SDK clients keep their limits", "", false],
    ["a failed host check keeps normal limits", "fail", false],
] as const) {
    test(name, async ($, on) => {
        setUsage(on, 115000);
        setBash(on, modest, false);
        setRead(on, [], 300, "x".repeat(79));
        const filenames = Array.from({ length: 100 }, (_, i) => `/repo/${"x".repeat(60)}/${i}.ts`);
        on("tool.call", { tool: "Glob" }, () => ({
            result: { filenames, numFiles: filenames.length, durationMs: 1, truncated: false },
        }));
        expect(await startChat($, on, host, isInteractive)).toBe(isInteractive ? 0 : 1);
        await runStep($, 0);
        expect(await getOutput($)).toBe(modest);
        expect(await getOutput($)).toBe(modest);
        const full = await $.tool.call({ tool: "Read", file_path: "/repo/foo.ts", allow_large: true });
        expect((full.result as { file: { numLines: number } }).file.numLines).toBe(300);
        const glob = await $.tool.call({ tool: "Glob", pattern: "**/*.ts" });
        expect((glob.result as { filenames: string[] }).filenames).toEqual(filenames);
    });
}

test("OpenIDEA keeps the first file whole within the normal limit on each step", async ($, on) => {
    setUsage(on, 20000);
    setRead(on, [], 100, "x".repeat(69));
    await startChat($, on);
    await runStep($, 0);
    const first = await $.tool.call({ tool: "Read", file_path: "/repo/foo.ts" });
    expect(first.context ?? []).toEqual([]);
    const second = await $.tool.call({ tool: "Read", file_path: "/repo/bar.ts" });
    expect((second.context ?? []).join(" ")).toContain("offset 32");
    await runStep($, 1);
    const rest = await $.tool.call({ tool: "Read", file_path: "/repo/bar.ts", offset: 32 });
    expect(rest.context ?? []).toEqual([]);
    expect((rest.result as { file: { numLines: number } }).file.numLines).toBe(69);
});

test("OpenIDEA shares space within a step and only the next main step starts fresh", async ($, on) => {
    setUsage(on, 115000);
    setBash(on, modest, false);
    await startChat($, on);
    await runStep($, 0);
    expect(await getOutput($)).toBe(modest);
    await runStep($, 0, "helper");
    const ran = await $.tool.call({ tool: "Bash", command: "npm test" });
    const out = (ran.result as { stdout: string }).stdout;
    expect(out.length < 900).toBe(true);
    expect(out).toContain("ok line 0");
    expect(out).toContain("ok line 119");
    expect((ran.context ?? []).join(" ")).toContain("/tmp/full.txt");
    await runStep($, 1);
    expect(await getOutput($)).toBe(modest);
});

test("OpenIDEA counts reads, grep and commands together and keeps a way to read more", async ($, on) => {
    setUsage(on, 20000);
    setRead(on, [], 100, "x".repeat(39));
    setBash(on, modest, false);
    on("tool.call", { tool: "Grep" }, () => ({
        result: { mode: "content" as const, numFiles: 1, filenames: ["foo.ts"], content: "a match\n".repeat(400) },
    }));
    await startChat($, on);
    await runStep($, 0);
    const first = await $.tool.call({ tool: "Read", file_path: "/repo/foo.ts" });
    expect(first.context ?? []).toEqual([]);
    const grep = await $.tool.call({ tool: "Grep", pattern: "match", output_mode: "content" });
    expect((grep.result as { content: string }).content.length < 1300).toBe(true);
    expect((await getOutput($)).length < 1300).toBe(true);
    const read = await $.tool.call({ tool: "Read", file_path: "/repo/bar.ts" });
    expect((read.result as { file: { numLines: number } }).file.numLines).toBe(55);
    expect((read.context ?? []).join(" ")).toContain("offset 56");
    const rest = await $.tool.call({ tool: "Read", file_path: "/repo/bar.ts", offset: 56, allow_large: true });
    expect((rest.result as { file: { numLines: number } }).file.numLines).toBe(45);
    expect(rest.context ?? []).toEqual([]);
    const code = await $.tool.call({ tool: "Bash", command: "cat foo.ts" });
    expect((code.result as { stdout: string }).stdout.startsWith("ok line 0")).toBe(true);
    expect((code.context ?? []).join(" ")).toContain("/tmp/full.txt");
    await runStep($, 1);
    await $.tool.call({ tool: "Grep", pattern: "match", output_mode: "content" });
    expect((await getOutput($)).length < 1900).toBe(true);
});

test("OpenIDEA counts large reads from the first file even with an explicit limit", async ($, on) => {
    setUsage(on, 20000);
    setRead(on, [], 320, "x".repeat(99));
    await startChat($, on);
    await runStep($, 0);
    const first = await $.tool.call({ tool: "Read", file_path: "/repo/foo.ts", allow_large: true });
    expect((first.context ?? []).join(" ")).toContain("offset 49");
    const next = await $.tool.call({ tool: "Read", file_path: "/repo/foo.ts", offset: 49, allow_large: true });
    expect((next.context ?? []).join(" ")).toContain("offset 71");
    await runStep($, 1);
    const wide = await $.tool.call({ tool: "Read", file_path: "/repo/bar.ts", limit: 110, allow_large: true });
    expect((wide.context ?? []).join(" ")).toContain("offset 76");
});

test("OpenIDEA can recover a partial line and counts it against later reads", async ($, on) => {
    setUsage(on, 20000);
    const line = "x".repeat(10000);
    setRead(on, [], 1, line);
    await startChat($, on);
    await runStep($, 0);
    const input = { tool: "Read" as const, file_path: "/repo/min.js", allow_large: true };
    const cut = await $.tool.call(input);
    expect((cut.context ?? []).join(" ")).toContain("offset 1, limit 1 and allow_large");
    await runStep($, 1);
    const full = await $.tool.call({ ...input, offset: 1, limit: 1 });
    expect((full.result as { file: { content: string } }).file.content).toBe(line);
    const later = await $.tool.call({ ...input, file_path: "/repo/other.js" });
    expect((later.result as { file: { content: string } }).file.content.length).toBe(2200);
});

test("OpenIDEA counts paths, keeps whole names and gives the next Grep offset", async ($, on) => {
    setUsage(on, 115000);
    const names = Array.from({ length: 100 }, (_, i) => `${String(i).padStart(2, "0")}/${"x".repeat(93)}.ts`);
    on("tool.call", { tool: "Glob" }, () => ({
        result: { filenames: names, numFiles: names.length, durationMs: 1, truncated: false, totalMatches: 100 },
    }));
    on("tool.call", { tool: "Grep" }, ($, e) => {
        expect(e.head_limit).toBe(60);
        const filenames = names.slice(e.offset, (e.offset ?? 0) + 60);
        return { result: { filenames, numFiles: filenames.length, totalFiles: names.length } };
    });
    await startChat($, on);
    await runStep($, 0);
    const glob = await $.tool.call({ tool: "Glob", pattern: "**/*.ts" });
    const files = glob.result as { filenames: string[]; numFiles: number; totalMatches: number; truncated: boolean };
    expect(files.filenames).toEqual(names.slice(0, 30));
    expect(files.numFiles).toBe(30);
    expect(files.totalMatches).toBe(100);
    expect(files.truncated).toBe(true);
    const grep = await $.tool.call({ tool: "Grep", pattern: "ok", head_limit: 0, offset: 7 });
    expect((grep.result as { filenames: string[] }).filenames).toEqual(names.slice(7, 15));
    expect((grep.context ?? []).join(" ")).toContain("offset 15");
    await runStep($, 1);
    const next = await $.tool.call({ tool: "Grep", pattern: "ok", head_limit: 0, offset: 15 });
    expect((next.result as { filenames: string[] }).filenames).toEqual(names.slice(15, 45));
    const more = await $.tool.call({ tool: "Glob", pattern: "**/*.ts" });
    expect((more.result as { numFiles: number }).numFiles).toBe(8);
});

test("OpenIDEA leaves failed commands, background jobs and unsaved output intact", async ($, on) => {
    setUsage(on, 115000);
    on("fs.write", () => { throw new Error("disk full"); });
    on("tool.call", { tool: "Bash" }, ($, e) => e.command === "fail"
        ? { isError: true as const, result: { stdout: noisy, stderr: "" } }
        : { result: { stdout: noisy, stderr: "", interrupted: false, rawOutputPath: e.command === "job" ? "/tmp/full.txt" : undefined } });
    await startChat($, on);
    await runStep($, 0);
    for (const command of ["fail", "job", "unsaved"]) {
        const ran = await $.tool.call({ tool: "Bash", command, run_in_background: command === "job" });
        expect((ran.result as { stdout: string }).stdout).toBe(noisy);
    }
});

async function appendPage($: Engine, text: string, tool = "WebFetch", isError = false): Promise<unknown> {
    const block = { type: "tool_result", tool_use_id: "call", content: text, is_error: isError };
    const row = await $.session.append({
        door: "tool-result",
        origin: { kind: "tool", tool },
        uuid: "page",
        message: { type: "user", role: "user", content: [block] },
    });
    return row.message?.content[0]?.content;
}

for (const [tokens, limit] of [[20000, 12000], [100000, 6000]] as const) {
    test(`shortens raw web pages to ${limit} chars and saves the fetched text with its source`, async ($, on) => {
        setUsage(on, tokens);
        const start = "Fetched https://example.org (HTTP 200 OK).\n<fetched-web-content>\nfirst";
        const end = "last\n</fetched-web-content>";
        const text = start + "x".repeat(24000) + end;
        const writes: string[] = [];
        on("fs.write", ($, e) => {
            writes.push(e.text);
            return { value: undefined };
        });
        const preview = await appendPage($, text) as string;
        expect(preview).toContain(start);
        expect(preview).toContain(`${end}\nFull page: /tmp/claude-cmd-out/fetch-page-0.txt`);
        expect(preview.length < limit + 250).toBe(true);
        expect(await appendPage($, start + end)).toBe(start + end);
        expect(await appendPage($, text, "Read")).toBe(text);
        expect(await appendPage($, text, "WebFetch", true)).toBe(text);
        expect(await appendPage($, text.slice(0, -1))).toBe(text.slice(0, -1));
        expect(writes).toEqual([text]);
    });
}

test("keeps the whole page when saving it fails", async ($, on) => {
    setUsage(on, 100000);
    on("fs.write", () => { throw new Error("disk full"); });
    const text = `Fetched https://example.org\n<fetched-web-content>\n${"x".repeat(20000)}\n</fetched-web-content>`;
    expect(await appendPage($, text)).toBe(text);
});

test("cuts giant Bash output keeping error lines and full path even in a small chat", async ($, on) => {
    setUsage(on, 20000);
    setBash(on, noisy, false);
    const ran = await $.tool.call({ tool: "Bash", command: "npm test" });
    const out = ran.result as { stdout: string };
    expect(out.stdout.length < noisy.length).toBe(true);
    expect(out.stdout).toContain("ERROR: sugar cane searcher broke");
    expect(out.stdout).toContain("line 0 all good here");
    expect(out.stdout).toContain("tail 399 all good here");
    expect((ran.context ?? []).join(" ")).toContain("/tmp/full.txt");
});

test("keeps normal Bash output whole and strips ANSI and repeated spam lines", async ($, on) => {
    let stdout = modest;
    setUsage(on, 20000);
    on("tool.call", { tool: "Bash" }, () => ({
        result: { stdout, stderr: "", interrupted: false, rawOutputPath: "/tmp/full.txt" },
    }));
    const normal = await $.tool.call({ tool: "Bash", command: "npm test" });
    expect((normal.result as { stdout: string }).stdout).toBe(modest);

    stdout = [
        "\x1b[32mbuild ok\x1b[0m",
        "progress 10%\rprogress 100%",
        "",
        "",
        "",
        ...Array.from({ length: 8 }, () => "spam line"),
    ].join("\n");
    const cleaned = await $.tool.call({ tool: "Bash", command: "build" });
    const out = (cleaned.result as { stdout: string }).stdout;
    expect(out).not.toContain("\x1b[");
    expect(out).toContain("progress 100%");
    expect(out).not.toContain("progress 10%");
    expect(out).toContain("[repeated 7 more times]");
});

test("a full chat fits both streams and keeps diagnostics and the full output path", async ($, on) => {
    setUsage(on, 115000);
    on("tool.call", { tool: "Bash" }, () => ({
        result: { stdout: noisy, stderr: "warning: old config\n" + modest, interrupted: false, rawOutputPath: "/tmp/log.txt" },
    }));
    const ran = await $.tool.call({ tool: "Bash", command: "npm test" });
    const out = ran.result as { stdout: string; stderr: string };
    expect(out.stdout.length + out.stderr.length < 1650).toBe(true);
    expect(out.stdout).toContain("ERROR: sugar cane searcher broke");
    expect(out.stderr).toContain("warning: old config");
    expect((ran.context ?? []).join(" ")).toContain("/tmp/log.txt");
});

test("a giant line can be recovered without skipping it", async ($, on) => {
    setUsage(on, 115000);
    setRead(on, [], 1, "x".repeat(12000));
    const ran = await $.tool.call({ tool: "Read", file_path: "/repo/log.txt" });
    expect((ran.context ?? []).join(" ")).toContain("offset 1, limit 1 and allow_large");
    const full = await $.tool.call({ tool: "Read", file_path: "/repo/log.txt", offset: 1, limit: 1, allow_large: true });
    expect((full.result as { file: { content: string } }).file.content.length).toBe(12000);
});

test("failed commands keep their whole output", async ($, on) => {
    setUsage(on, 170000);
    setBash(on, noisy, true);
    const ran = await $.tool.call({ tool: "Bash", command: "npm test" });
    expect((ran.result as { stdout: string }).stdout).toBe(noisy);
});

for (const [name, prompt, expected] of [
    ["a lookup subagent goes to haiku", "grep where is the sugar cane searcher defined, which file and line numbers", "haiku"],
    ["real work keeps the main model", "implement the new auction house module across the codebase", undefined],
] as const) {
    test(name, async ($, on) => {
        const models: (string | undefined)[] = [];
        setUsage(on, 20000);
        on("agent.spawn", ($, e) => {
            models.push(e.model);
            return { model: e.model ?? "opus" };
        });
        await $.agent.spawn({ tool_use_id: "t1", prompt, description: "find", subagentType: "general-purpose", provider: { plugin: "core", tier: "core" }, parentModel: "opus", background: false, fork: false });
        expect(models).toEqual([expected]);
    });
}

test("subagent spawn adds a scaled reply budget unless forked or already budgeted", async ($, on) => {
    const prompts: string[] = [];
    setUsage(on, 100000);
    on("agent.spawn", ($, e) => {
        prompts.push(e.prompt);
        return { model: e.model ?? "opus" };
    });
    await $.agent.spawn({ tool_use_id: "t1", prompt: "inspect parser", description: "check", subagentType: "general-purpose", provider: { plugin: "core", tier: "core" }, parentModel: "opus", background: false, fork: false });
    await $.agent.spawn({ tool_use_id: "t2", prompt: "keep under 500 chars", description: "check", subagentType: "general-purpose", provider: { plugin: "core", tier: "core" }, parentModel: "opus", background: false, fork: false });
    await $.agent.spawn({ tool_use_id: "t3", prompt: "forked work", description: "check", subagentType: "general-purpose", provider: { plugin: "core", tier: "core" }, parentModel: "opus", background: false, fork: true });
    expect(prompts[0]).toContain("[Budget: keep the final reply under 1500 chars;");
    expect(prompts[1]).toBe("keep under 500 chars");
    expect(prompts[2]).toBe("forked work");
});

for (const [name, command, isCode] of [
    ["a sed code view keeps the start in one piece", "cd src; sed -n '1,400p' HUD.java", true],
    ["a piped code view keeps the start in one piece", "sed -n 1,400p HUD.java | cut -c1-170", true],
    ["a log view still keeps error lines", "cat build.log", false],
    ["a build still keeps error lines", "cat pom.xml && mvn package", false],
] as const) {
    test(name, async ($, on) => {
        setUsage(on, 10000);
        setBash(on, noisy, false);
        const ran = await $.tool.call({ tool: "Bash", command });
        const stdout = (ran.result as { stdout: string }).stdout;
        expect(stdout.includes("ERROR: sugar cane searcher broke")).toBe(!isCode);
        expect(stdout.includes("[cut ")).toBe(!isCode);
        expect(stdout.length > 5000).toBe(isCode);
        expect((ran.context ?? []).join(" ")).toContain(isCode ? "showed the first" : "trimmed");
    });
}

test("Bash strips null bytes from output", async ($, on) => {
    setUsage(on, 10000);
    setBash(on, "ok\x00line\nsecond\x00value", false);
    const ran = await $.tool.call({ tool: "Bash", command: "echo test" });
    const stdout = (ran.result as { stdout: string }).stdout;
    expect(stdout.includes("\x00")).toBe(false);
    expect(stdout).toContain("ok line");
});

test("tighter Read grace and low-fill Grep cap trim oversized output", async ($, on) => {
    setUsage(on, 10000);
    const longRead = Array.from({ length: 80 }, (_, idx) => `line ${idx} ` + "x".repeat(90)).join("\n");
    on("tool.call", { tool: "Read" }, () => ({
        result: {
            type: "text" as const,
            file: { filePath: "wide.ts", content: longRead, numLines: 80, startLine: 1, totalLines: 80 },
        },
    }));
    const longGrep = Array.from({ length: 120 }, (_, idx) => `match ${idx} ` + "y".repeat(60)).join("\n");
    on("tool.call", { tool: "Grep" }, () => ({
        result: { mode: "content" as const, numFiles: 2, filenames: ["a.ts"], content: longGrep, numLines: 120 },
    }));
    const readRan = await $.tool.call({ tool: "Read", file_path: "wide.ts" });
    const readText = ((readRan.result as { file: { content: string } }).file).content;
    expect(readText.length < 4900).toBe(true);
    const grepRan = await $.tool.call({ tool: "Grep", pattern: "match", output_mode: "content" });
    const grepText = (grepRan.result as { content?: string }).content ?? "";
    expect(grepText.length < 5200).toBe(true);
});
