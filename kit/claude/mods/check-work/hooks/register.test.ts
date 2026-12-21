import type { On } from "claude-code";
import { expect, test } from "claude-code/testing";

function getLocal(path: string): string {
    return path.replace(/\\/g, "/").replace(/^[A-Za-z]:/, "");
}

function setup(on: On, files: Record<string, string>, isFailing = false, env: Record<string, string> = {}): void {
    on("turn.start", ($, e) => ({ turnId: e.turnId }));
    on("classic.Stop", () => ({}));
    on("env.get", ($, e) => ({ value: env[e.name] ?? "" }));
    on("fs.exists", ($, e) => ({ value: getLocal(e.path) in files }));
    on("fs.read", ($, e) => ({ value: files[getLocal(e.path)] ?? "" }));
    on("fs.list", ($, e) => {
        const dir = getLocal(e.path);
        return {
            value: Object.keys(files)
                .filter((path) => path.startsWith(`${dir}/`) && !path.slice(dir.length + 1).includes("/"))
                .map((path) => ({ name: path.slice(dir.length + 1), kind: "file" as const, size: 0, mtimeMs: 0, isLink: false })),
        };
    });
    on("tool.call", ($, e) => {
        if (e.tool === "Bash" && isFailing) {
            return { isError: true as const, result: { stdout: "1 failed", stderr: "" } };
        }
        return { result: {} as never };
    });
}

const node = { "/repo/package.json": JSON.stringify({ scripts: { test: "vitest run" } }) };

test("changed code with no check sends the model back with the test command", async ($, on) => {
    setup(on, node);
    await $.turn.start({ text: "fix it", turnId: "1" });
    await $.tool.call({ tool: "Edit", file_path: "/repo/src/bot.ts", old_string: "a", new_string: "b" });
    const done = await $.classic.Stop({ stop_hook_active: false });
    expect(done.block ?? "").toContain('cd "/repo" && npm test');
});

test("a passing check after the edits lets the turn end", async ($, on) => {
    setup(on, node);
    await $.turn.start({ text: "fix it", turnId: "1" });
    await $.tool.call({ tool: "Edit", file_path: "/repo/src/bot.ts", old_string: "a", new_string: "b" });
    await $.tool.call({ tool: "Bash", command: "cd /repo && npm test" });
    const done = await $.classic.Stop({ stop_hook_active: false });
    expect(done.block).toBeUndefined();
});

test("a failed check sends the model back once", async ($, on) => {
    setup(on, node, true);
    await $.turn.start({ text: "fix it", turnId: "1" });
    await $.tool.call({ tool: "Write", file_path: "/repo/src/bot.ts", content: "x" });
    await $.tool.call({ tool: "Bash", command: "npx vitest run" });
    const first = await $.classic.Stop({ stop_hook_active: false });
    const second = await $.classic.Stop({ stop_hook_active: false });
    expect(first.block ?? "").toContain("failed after your code changes");
    expect(second.block).toBeUndefined();
});

test("an edit after the check needs a new check", async ($, on) => {
    setup(on, node);
    await $.turn.start({ text: "fix it", turnId: "1" });
    await $.tool.call({ tool: "Edit", file_path: "/repo/src/bot.ts", old_string: "a", new_string: "b" });
    await $.tool.call({ tool: "Bash", command: "npm test" });
    await $.tool.call({ tool: "Edit", file_path: "/repo/src/bot.ts", old_string: "b", new_string: "c" });
    const done = await $.classic.Stop({ stop_hook_active: false });
    expect(done.block ?? "").toContain("npm test");
});

test("docs only, grep, or a stop hook already active leave the turn alone", async ($, on) => {
    setup(on, node);
    await $.turn.start({ text: "docs", turnId: "1" });
    await $.tool.call({ tool: "Edit", file_path: "/repo/README.md", old_string: "a", new_string: "b" });
    expect((await $.classic.Stop({ stop_hook_active: false })).block).toBeUndefined();
    await $.turn.start({ text: "code", turnId: "2" });
    await $.tool.call({ tool: "Edit", file_path: "/repo/src/bot.ts", old_string: "a", new_string: "b" });
    await $.tool.call({ tool: "Bash", command: 'grep -rn "test" src' });
    expect((await $.classic.Stop({ stop_hook_active: true })).block).toBeUndefined();
});

test("loose python files get a compile check", async ($, on) => {
    setup(on, {});
    await $.turn.start({ text: "fix it", turnId: "1" });
    await $.tool.call({ tool: "Edit", file_path: "/scripts/tool.py", old_string: "a", new_string: "b" });
    const done = await $.classic.Stop({ stop_hook_active: false });
    expect(done.block ?? "").toContain('python -m py_compile "/scripts/tool.py"');
});

test("java gradle projects compile classes", async ($, on) => {
    setup(on, { "/pit/build.gradle.kts": "", "/pit/gradlew": "" });
    await $.turn.start({ text: "fix it", turnId: "1" });
    await $.tool.call({ tool: "Edit", file_path: "/pit/src/main/java/pit/Game.java", old_string: "a", new_string: "b" });
    const done = await $.classic.Stop({ stop_hook_active: false });
    expect(done.block ?? "").toContain('cd "/pit" && ./gradlew classes -q');
});

for (const [name, files, target, expected] of [
    ["windows unittest repo", { "/app/main.py": "", "/app/tests": "" }, "/app/main.py", 'cd "/app" && py -B -m unittest discover -s tests'],
    ["windows pytest repo", { "/app/pyproject.toml": "[tool.pytest.ini_options]\n", "/app/tests": "" }, "/app/main.py", 'cd "/app" && py -B -m pytest -q -x'],
    ["windows loose python file", {}, "/scripts/tool.py", 'py -B -m py_compile "/scripts/tool.py"'],
] as const) {
    test(name, async ($, on) => {
        setup(on, files, false, { OS: "Windows_NT" });
        await $.turn.start({ text: "fix it", turnId: "1" });
        await $.tool.call({ tool: "Edit", file_path: target, old_string: "a", new_string: "b" });
        const done = await $.classic.Stop({ stop_hook_active: false });
        expect(done.block ?? "").toContain(expected);
    });
}
