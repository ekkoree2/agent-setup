import type { EngineInterface, Register } from "claude-code";

type Check = { command: string; isPassed: boolean };

function isCode(path: string): boolean {
    return /\.(py|pyi|ts|tsx|js|jsx|mjs|cjs|go|rs|java|kt|kts|scala|cs|fs|c|cc|cpp|h|hpp|swift|rb|php|lua|dart|zig|vue|svelte)$/i.test(path);
}

function isCheck(command: string): boolean {
    for (const part of command.split(/&&|\|\||;|\|/)) {
        const words = part.trim().split(/\s+/);
        while (words.length > 0 && /^(\w+=\S*|sudo|time|env)$/.test(words[0] ?? "")) {
            words.shift();
        }
        const head = (words[0] ?? "").replace(/^\.\//, "").replace(/\.(exe|cmd|bat)$/i, "").split(/[\\/]/).pop()?.toLowerCase() ?? "";
        const rest = words.slice(1).join(" ").toLowerCase();
        if (/^(pytest|tsc|mypy|pyright|ruff|eslint|jest|vitest|mocha|javac|gofmt|tox|nox)$/.test(head)) {
            return true;
        }
        if (/^(npx|bunx|pnpx|uvx)$/.test(head) && /\b(pytest|tsc|mypy|pyright|ruff|eslint|jest|vitest|mocha)\b/.test(rest)) {
            return true;
        }
        if (/^(npm|pnpm|yarn|bun|npx|cargo|go|mvn|mvnw|gradle|gradlew|dotnet|make|uv|deno|swift)$/.test(head) && /\b(test|tests|check|build|compile|lint|vet|clippy|typecheck|tsc|verify|classes|package)\b/.test(rest)) {
            return true;
        }
        if (/^(python|python3|py)$/.test(head) && /(-m\s+(pytest|unittest|py_compile|compileall|mypy|ruff)|\btest\w*\.py\b|-c\s)/.test(rest)) {
            return true;
        }
        if (head === "node" && /--check|--test|\btest\w*\.[cm]?js\b/.test(rest)) {
            return true;
        }
        if (head === "claude" && /\bplugin\s+(test|validate)\b/.test(rest)) {
            return true;
        }
    }
    return false;
}

function getParent(path: string): string {
    const clean = path.replace(/\\/g, "/").replace(/\/+$/, "");
    const cut = clean.lastIndexOf("/");
    return cut > 0 ? clean.slice(0, cut) : clean.slice(0, cut + 1);
}

async function getScript($: EngineInterface, dir: string): Promise<string> {
    try {
        const data = JSON.parse(await $.fs.read(`${dir}/package.json`)) as { scripts?: Record<string, string> };
        const scripts = data.scripts ?? {};
        const tool = (await $.fs.exists(`${dir}/pnpm-lock.yaml`)) ? "pnpm" : (await $.fs.exists(`${dir}/yarn.lock`)) ? "yarn" : (await $.fs.exists(`${dir}/bun.lockb`)) ? "bun" : "npm";
        if (scripts.test && !/no test specified/.test(scripts.test)) {
            return `${tool} test`;
        }
        const name = ["typecheck", "check", "build", "lint"].find((key) => scripts[key]);
        return name ? `${tool} run ${name}` : "";
    } catch {
        return "";
    }
}

async function isWindows($: EngineInterface): Promise<boolean> {
    return (await $.env.get("OS").catch(() => "")) === "Windows_NT";
}

async function usesPytest($: EngineInterface, dir: string, names: readonly string[]): Promise<boolean> {
    if (names.includes("pytest.ini") || names.includes("conftest.py")) {
        return true;
    }
    for (const file of ["pyproject.toml", "requirements.txt"]) {
        if (!names.includes(file)) {
            continue;
        }
        const text = await $.fs.read(`${dir}/${file}`).catch(() => "");
        if (/\bpytest\b/i.test(text)) {
            return true;
        }
    }
    return false;
}

async function findCheck($: EngineInterface, files: readonly string[]): Promise<string> {
    const python = (await isWindows($)) ? "py -B" : "python";
    let dir = getParent(files[files.length - 1] ?? "");
    for (let step = 0; step < 8 && dir; step += 1) {
        const has = (name: string) => $.fs.exists(`${dir}/${name}`);
        if (await has("package.json")) {
            const script = await getScript($, dir);
            if (script) {
                return `cd "${dir}" && ${script}`;
            }
            if (await has("tsconfig.json")) {
                return `cd "${dir}" && npx -p typescript tsc --noEmit`;
            }
        }
        if (await has("tsconfig.json")) {
            return `cd "${dir}" && npx -p typescript tsc --noEmit`;
        }
        if (await has("Cargo.toml")) {
            return `cd "${dir}" && cargo check`;
        }
        if (await has("go.mod")) {
            return `cd "${dir}" && go vet ./...`;
        }
        if (await has("pom.xml")) {
            return `cd "${dir}" && ${(await has("mvnw")) ? "./mvnw" : "mvn"} -q compile`;
        }
        if ((await has("build.gradle")) || (await has("build.gradle.kts"))) {
            return `cd "${dir}" && ${(await has("gradlew")) ? "./gradlew" : "gradle"} classes -q`;
        }
        const names = (await $.fs.list(dir).catch(() => [])).map((entry) => entry.name);
        if (names.some((name) => /\.(sln|csproj|fsproj)$/i.test(name))) {
            return `cd "${dir}" && dotnet build`;
        }
        if (["pyproject.toml", "setup.py", "requirements.txt", "main.py"].some((name) => names.includes(name))) {
            if (await usesPytest($, dir, names)) {
                return `cd "${dir}" && ${python} -m pytest -q -x`;
            }
            if (names.includes("tests")) {
                return `cd "${dir}" && ${python} -m unittest discover -s tests`;
            }
            break;
        }
        const up = getParent(dir);
        if (up === dir) {
            break;
        }
        dir = up;
    }
    const pythonFiles = files.filter((path) => /\.pyi?$/i.test(path));
    if (pythonFiles.length > 0) {
        return `${python} -m py_compile ${[...new Set(pythonFiles)].map((path) => `"${path}"`).join(" ")}`;
    }
    const js = files.filter((path) => /\.[cm]?js$/i.test(path));
    if (js.length > 0) {
        return [...new Set(js)].map((path) => `node --check "${path}"`).join(" && ");
    }
    return "";
}

export const register: Register = (on) => {
    let edited: string[] = [];
    let check: Check | undefined;
    let isBlocked = false;

    on("turn.start", ($, e, next) => {
        if (!e.agentId) {
            edited = [];
            check = undefined;
            isBlocked = false;
        }
        return next(e);
    });

    on("tool.call", async ($, e, next) => {
        const ran = await next(e);
        if (ran.deny !== undefined) {
            return ran;
        }
        if ((e.tool === "Edit" || e.tool === "Write") && isCode(e.file_path) && !ran.isError) {
            edited.push(e.file_path);
            check = undefined;
        } else if (e.tool === "NotebookEdit" && !ran.isError) {
            check = undefined;
        } else if (e.tool === "Bash" && edited.length > 0 && !e.run_in_background && isCheck(e.command)) {
            check = { command: e.command, isPassed: !ran.isError };
        }
        return ran;
    });

    on("classic.Stop", async ($, e, next) => {
        const done = await next(e);
        if (done.block || e.stop_hook_active || isBlocked || edited.length === 0 || check?.isPassed) {
            return done;
        }
        if (check) {
            isBlocked = true;
            return { ...done, block: `check-work: \`${check.command.slice(0, 200)}\` failed after your code changes. Fix what fails and run it again. If it failed before your changes too, say so in one line, then finish.` };
        }
        const command = await findCheck($, edited);
        if (!command) {
            return done;
        }
        isBlocked = true;
        return { ...done, block: `check-work: you changed code but ran no test, build or type check. Run \`${command}\` (or a closer check for this project), fix what fails, then finish.` };
    });
};
