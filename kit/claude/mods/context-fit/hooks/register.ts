import type { EngineInterface, FsStat, Register } from "claude-code";

type ReadEntry = {
    mtimeMs: number;
    size: number;
    totalLines: number;
    ranges: Array<[number, number]>;
    warned?: string;
};

async function getFill($: EngineInterface): Promise<number> {
    const context = (await $.session.usage()).context;
    const room = Math.min(context.window || 120000, 120000);
    return (context.tokens ?? 0) / room;
}

async function checkOpenIdea($: EngineInterface): Promise<boolean> {
    try {
        const state = `${await $.env.get("USERPROFILE")}/.agent-setup`;
        const setup = JSON.parse(await $.fs.read(`${state}/setup.json`));
        const run = await $.process.run([setup.python, "-B", `${state}/hooks/gui.py`], { timeoutMs: 5000 });
        return run.exitCode === 0 && run.stdout.trim() === "openidea";
    } catch {
        return false;
    }
}

function scale(fill: number, big: number, small: number): number {
    if (fill <= 0.2) {
        return big;
    }
    if (fill >= 0.8) {
        return small;
    }
    return Math.round(big - (big - small) * ((fill - 0.2) / 0.6));
}

function cleanPath(path: string): string {
    return path.replace(/\\/g, "/").replace(/\/+/g, "/").toLowerCase();
}

async function getStat($: EngineInterface, path: string): Promise<FsStat | undefined> {
    try {
        return await $.fs.stat(path);
    } catch {
        return undefined;
    }
}

function addRange(ranges: Array<[number, number]>, start: number, end: number): Array<[number, number]> {
    const merged: Array<[number, number]> = [];
    const sorted = [...ranges, [start, end] as [number, number]].sort((a, b) => a[0] - b[0]);
    for (const [low, high] of sorted) {
        const last = merged[merged.length - 1];
        if (!last || low > last[1] + 1) {
            merged.push([low, high]);
        } else if (high > last[1]) {
            last[1] = high;
        }
    }
    return merged;
}

function cleanOutput(text: string): string {
    if (!text) {
        return text;
    }
    const stripped = text.replace(/\x00/g, " ").replace(/\x1b\[[0-9;?]*[ -/]*[@-~]/g, "").replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g, "");
    const lines = stripped.split("\n").map((line) => {
        const clean = line.replace(/\r$/, "");
        const last = clean.lastIndexOf("\r");
        return last >= 0 ? clean.slice(last + 1) : clean;
    });
    const out: string[] = [];
    let blanks = 0;
    let lastLine: string | undefined;
    let same = 0;
    const flushSame = (): void => {
        if (same >= 5) {
            out.push(`... [repeated ${same - 1} more times]`);
        } else if (same > 1 && lastLine !== undefined) {
            for (let idx = 1; idx < same; idx += 1) {
                out.push(lastLine);
            }
        }
        same = 0;
    };
    for (const line of lines) {
        if (line.trim() === "") {
            flushSame();
            lastLine = undefined;
            blanks += 1;
            if (blanks <= 1) {
                out.push("");
            }
            continue;
        }
        blanks = 0;
        if (line === lastLine) {
            same += 1;
            continue;
        }
        flushSame();
        lastLine = line;
        same = 1;
        out.push(line);
    }
    flushSame();
    return out.join("\n");
}

function cutText(text: string, limit: number): string {
    if (text.length <= limit) {
        return text;
    }
    let slice = text.slice(0, limit);
    const cut = slice.lastIndexOf("\n");
    if (cut > limit / 2) {
        slice = slice.slice(0, cut);
    }
    return slice;
}

function trim(text: string, limit: number): string {
    if (text.length <= limit) {
        return text;
    }
    const side = Math.floor(limit * 0.4);
    let head = text.slice(0, side);
    let tail = text.slice(-side);
    if (head.lastIndexOf("\n") > side / 2) {
        head = head.slice(0, head.lastIndexOf("\n"));
    }
    if (tail.indexOf("\n") >= 0 && tail.indexOf("\n") < side / 2) {
        tail = tail.slice(tail.indexOf("\n") + 1);
    }
    const middle = text.slice(head.length, text.length - tail.length);
    const picked: string[] = [];
    let room = limit - head.length - tail.length;
    for (const line of middle.split("\n")) {
        if (!/error|fail|exception|traceback|panic|assert|warn|denied|cannot|not found|undefined|expected/i.test(line)) {
            continue;
        }
        const short = line.length > 300 ? `${line.slice(0, 300)} ...` : line;
        if (short.length + 1 > room) {
            break;
        }
        picked.push(short);
        room -= short.length + 1;
    }
    const cut = middle.split("\n").length - picked.length;
    const marker = picked.length > 0 ? `... [cut ${cut} lines, kept ${picked.length} error lines] ...` : `... [cut ${cut} lines] ...`;
    return [head, marker, ...picked, picked.length > 0 ? "..." : "", tail].filter((part) => part !== "").join("\n");
}

function isCodeView(command: string): boolean {
    if (/\.(log|txt|out|jsonl?|csv)\b/i.test(command)) {
        return false;
    }
    const parts = command.replace(/'[^']*'|"[^"]*"/g, "x").split(/&&|\|\||[;|\n]/).map((part) => part.trim()).filter(Boolean);
    return parts.some((part) => /^(sed -n|cat|head|tail|nl)\s/.test(part))
        && parts.every((part) => /^(cd|echo|sed -n|cat|head|tail|nl|cut)\b/.test(part));
}

async function saveFull($: EngineInterface, id: string, text: string): Promise<string> {
    try {
        const temp = (await $.env.get("TEMP")) || (await $.env.get("TMPDIR")) || "/tmp";
        const path = `${temp.replace(/\\/g, "/")}/claude-cmd-out/${id.replace(/[^a-zA-Z0-9_-]/g, "_") || String(await $.clock.now())}.txt`;
        await $.fs.write(path, text);
        return path;
    } catch {
        return "";
    }
}

function isLookup(prompt: string): boolean {
    if (prompt.length > 900) {
        return false;
    }
    const text = prompt.toLowerCase();
    if (/\b(architect\w*|security|concurren\w*|refactor\w*|audit\w*|all files|broad|deep|multi[- ]file|codebase|across|implement\w*|migration\w*|diagnos\w*|root cause|complex|fix\w*|write|build|design|review)\b/.test(text)) {
        return false;
    }
    return /\b(greps?|lookups?|single[- ]file|log checks?|quick checks?|find lines?|line numbers?|list files?|locate|check if|where is|which file|inspect logs?|count|status|one file)\b/.test(text);
}

function hasBudgetNote(prompt: string): boolean {
    return /(\[budget:|under\s+\d[\d,]*\s*(chars?|characters?|words?|lines?)|max\s+\d[\d,]*\s*(chars?|words?|lines?)|<=?\s*\d[\d,]*\s*(chars?|words?|lines?))/i.test(prompt);
}

function isDeferredTool(name: string, isOpenIdea: boolean): boolean {
    return (isOpenIdea && (name === "Agent" || name === "Skill"))
        || name === "Workflow"
        || name === "ScheduleWakeup"
        || name === "SendFeedback"
        || name === "ReportFindings"
        || name === "ListAgents"
        || name === "AskUserQuestion";
}

function isHiddenAgent(name: string): boolean {
    return name === "statusline-setup"
        || name === "claude"
        || name === "Plan"
        || name === "claude-code-guide";
}

async function getSetting($: EngineInterface, key: string): Promise<unknown> {
    try {
        return await $.settings.read({ key });
    } catch {
        return undefined;
    }
}

function stripHiddenSkills(text: string, overrides: Record<string, unknown>): string | null | undefined {
    const lines = text.split("\n");
    let removed = 0;
    let keptBullets = 0;
    const kept: string[] = [];
    for (const line of lines) {
        const match = /^\s*-\s+(\S+?):(?:\s|$)/.exec(line);
        if (match) {
            const mode = overrides[match[1] ?? ""];
            if (mode === "user-invocable-only" || mode === "disabled") {
                removed += 1;
                continue;
            }
            keptBullets += 1;
        }
        kept.push(line);
    }
    if (removed === 0) {
        return undefined;
    }
    if (keptBullets === 0) {
        return null;
    }
    return kept.join("\n").trim();
}

export const register: Register = (on) => {
    const seenReads = new Map<string, ReadEntry>();
    let isOpenIdea = false;
    let spent = 0;

    function getRoom(fill: number, isCode: boolean): number {
        if (!isOpenIdea) {
            return Infinity;
        }
        if (isCode && spent === 0) {
            return scale(fill, 7500, 5000);
        }
        const floor = isCode ? scale(fill, 2200, 1600) : scale(fill, 1200, 800);
        return Math.max(floor, scale(fill, 5000, 3000) - spent);
    }

    function fitPaths(paths: string[], fill: number): string[] {
        const room = getRoom(fill, false);
        let size = 0;
        let count = 0;
        for (const path of paths) {
            if (count && size + path.length > room) {
                break;
            }
            size += path.length + 1;
            count += 1;
        }
        spent += size;
        return count === paths.length ? paths : paths.slice(0, count);
    }

    on("session.start", async ($, e, next) => {
        isOpenIdea = !e.isInteractive && await checkOpenIdea($);
        return next(e);
    });

    on("turn.step", async function* ($, e, next) {
        if (e.agentId === undefined) {
            spent = 0;
        }
        return yield* next(e);
    });

    on("tool.describe", async ($, e, next) => {
        const done = await next(e);
        if (e.provider.plugin === "engine" && !e.isDeferred && isDeferredTool(e.tool, isOpenIdea)) {
            return { ...done, isDeferred: true };
        }
        return done;
    });

    on("agent.offer", async ($, e, next) => {
        if (e.agentId) {
            return next(e);
        }
        if (e.agent === "advisor") {
            const advisor = await getSetting($, "advisorModel");
            if (typeof advisor !== "string" || !advisor.trim()) {
                return { isOffered: false };
            }
            return next(e);
        }
        if (e.provider.plugin === "engine" && isHiddenAgent(e.agent)) {
            return { isOffered: false };
        }
        return next(e);
    });

    on("prompt.attachment", { type: "skill_listing" }, async ($, e, next) => {
        const raw = await getSetting($, "skillOverrides");
        if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
            return next(e);
        }
        const cleaned = stripHiddenSkills(e.text, raw as Record<string, unknown>);
        if (cleaned === undefined) {
            return next(e);
        }
        if (cleaned === null) {
            return { text: null };
        }
        return next({ ...e, text: cleaned });
    });

    on("session.compact", async ($, e, next) => {
        const done = await next(e);
        if (!e.agentId && !done.skip && e.trigger !== "precompute") {
            for (const read of seenReads.values()) {
                read.warned = undefined;
            }
        }
        return done;
    });

    on("tool.call", { tool: "Edit" }, async ($, e, next) => {
        const ran = await next(e);
        if (!e.agentId && ran.deny === undefined && !ran.isError) {
            seenReads.delete(cleanPath(e.file_path));
        }
        return ran;
    });

    on("tool.call", { tool: "Write" }, async ($, e, next) => {
        const ran = await next(e);
        if (!e.agentId && ran.deny === undefined && !ran.isError) {
            seenReads.delete(cleanPath(e.file_path));
        }
        return ran;
    });

    on("tool.call", { tool: "Read" }, async ($, e, next) => {
        if (e.agentId || e.pages || (e.allow_large && !isOpenIdea)) {
            return next(e);
        }
        if (/\.(png|jpe?g|gif|webp|bmp|ico|svg|pdf|ipynb)$/i.test(e.file_path)) {
            return next(e);
        }
        const key = cleanPath(e.file_path);
        const stat = await getStat($, e.file_path);
        const cached = seenReads.get(key);
        if (cached && stat && stat.kind === "file") {
            if (stat.mtimeMs !== cached.mtimeMs || stat.size !== cached.size) {
                seenReads.delete(key);
            } else {
                const reqStart = Math.max(1, e.offset ?? 1);
                const seenEnd = cached.ranges.find(([low, high]) => low <= reqStart && high >= reqStart)?.[1] ?? 0;
                const reqEnd = e.limit !== undefined ? Math.min(cached.totalLines, reqStart + e.limit - 1) : seenEnd;
                if (reqEnd - reqStart + 1 >= 60 && seenEnd >= reqEnd) {
                    const tag = `${reqStart}-${reqEnd}`;
                    if (cached.warned === tag) {
                        cached.warned = undefined;
                    } else {
                        cached.warned = tag;
                        const note = `context-fit: lines ${reqStart}-${reqEnd} of ${e.file_path} are unchanged and already in this chat. Use the summary, read just the missing lines with offset and limit, or retry once if needed.`;
                        return {
                            result: {
                                type: "text" as const,
                                file: {
                                    filePath: e.file_path,
                                    content: "",
                                    numLines: 0,
                                    startLine: reqStart,
                                    totalLines: cached.totalLines,
                                },
                            },
                            context: [note],
                        };
                    }
                }
            }
        }
        const fill = await getFill($);
        const softLines = scale(fill, 120, 80);
        const maxLines = scale(fill, 400, 200);
        const charCap = e.limit === undefined ? scale(fill, 4800, 3200) : scale(fill, 7500, 5000);
        let wantedLimit: number | undefined;
        if (e.limit === undefined) {
            wantedLimit = softLines;
        } else if (e.limit > maxLines) {
            wantedLimit = maxLines;
        }
        let ran = await next(wantedLimit !== undefined ? { ...e, limit: wantedLimit + 100 } : e);
        if (wantedLimit !== undefined && ran.deny === undefined && ran.isError) {
            ran = await next({ ...e, limit: wantedLimit });
        }
        if (ran.deny !== undefined || ran.isError || ran.result.type !== "text") {
            return ran;
        }
        const file = ran.result.file;
        let content = file.content;
        let numLines = file.numLines;
        const goal = e.limit !== undefined ? Math.min(file.totalLines, file.startLine + e.limit - 1) : file.totalLines;
        const isWhole = wantedLimit === undefined || file.startLine + file.numLines - 1 >= goal;
        if (!isWhole && wantedLimit !== undefined) {
            content = content.split("\n").slice(0, wantedLimit).join("\n");
        }
        const room = getRoom(fill, true);
        const isSingleLine = e.allow_large && e.limit === 1;
        if (!isSingleLine && content.length > Math.min(charCap + (isWhole ? 2200 : 160), room + 160)) {
            content = cutText(content, Math.min(charCap, room));
        }
        spent += content.length;
        const isTextCut = content.length < file.content.length;
        if (isTextCut) {
            numLines = content ? content.split("\n").length : 0;
        }
        const end = Math.min(file.totalLines, file.startLine + Math.max(numLines, 1) - 1);
        const isPartial = isTextCut && file.content[content.length] !== "\n";
        if (stat && stat.kind === "file" && numLines > 0 && !isPartial) {
            if (seenReads.size >= 256 && !seenReads.has(key)) {
                seenReads.delete(seenReads.keys().next().value!);
            }
            const prior = seenReads.get(key);
            const ranges = prior && prior.mtimeMs === stat.mtimeMs && prior.size === stat.size
                ? addRange(prior.ranges, file.startLine, end)
                : [[file.startLine, end] as [number, number]];
            seenReads.set(key, {
                mtimeMs: stat.mtimeMs,
                size: stat.size,
                totalLines: file.totalLines,
                ranges,
            });
        }
        const isCut = (wantedLimit !== undefined && end < goal) || isTextCut;
        if (!isCut) {
            return ran;
        }
        const note = isPartial
            ? `context-fit: line ${end} is partial. Use Grep or Read with offset ${end}, limit 1 and allow_large.`
            : `context-fit: lines ${file.startLine}-${end}/${file.totalLines}; continue at offset ${end + 1}.`;
        const nextResult = isTextCut
            ? { ...ran.result, file: { ...file, content, numLines } }
            : ran.result;
        return { ...ran, result: nextResult, context: [...(ran.context ?? []), note] };
    });

    on("tool.call", { tool: "Glob" }, async ($, e, next) => {
        const ran = await next(e);
        if (!isOpenIdea || e.agentId || ran.deny !== undefined || ran.isError) {
            return ran;
        }
        const out = ran.result;
        const filenames = fitPaths(out.filenames, await getFill($));
        if (filenames.length === out.filenames.length) {
            return ran;
        }
        const totalMatches = out.totalMatches ?? (out.truncated || out.timedOut ? undefined : out.numFiles);
        return { ...ran, result: { ...out, filenames, numFiles: filenames.length, truncated: true, totalMatches } };
    });

    on("tool.call", { tool: "Grep" }, async ($, e, next) => {
        if (e.agentId) {
            return next(e);
        }
        const fill = await getFill($);
        const mode = e.output_mode ?? "files_with_matches";
        const defaultLimit = mode === "content" ? scale(fill, 80, 30) : scale(fill, 60, 25);
        const maxLimit = scale(fill, 150, 60);
        let wantedLimit: number | undefined;
        if (e.head_limit === undefined) {
            wantedLimit = defaultLimit;
        } else if (e.head_limit > maxLimit || (isOpenIdea && e.head_limit === 0)) {
            wantedLimit = maxLimit;
        }
        const ran = await next(wantedLimit !== undefined ? { ...e, head_limit: wantedLimit } : e);
        if (ran.deny !== undefined || ran.isError) {
            return ran;
        }
        const out = ran.result;
        if (isOpenIdea && mode === "files_with_matches") {
            const filenames = fitPaths(out.filenames, fill);
            if (filenames.length < out.filenames.length) {
                const result = { ...out, filenames, numFiles: filenames.length, appliedLimit: filenames.length };
                const note = `context-fit: continue Grep at offset ${(e.offset ?? 0) + filenames.length}.`;
                return { ...ran, result, context: [...(ran.context ?? []), note] };
            }
        }
        const charCap = Math.min(scale(fill, 5000, 2000), getRoom(fill, false));
        let content = out.content;
        let isTrimmed = false;
        if (typeof content === "string" && content.length > charCap) {
            const kept = cutText(content, charCap);
            content = `${kept}\n... [cut ${content.length - kept.length} chars]`;
            isTrimmed = true;
        }
        spent += content?.length ?? 0;
        const isHitLimit = wantedLimit !== undefined
            && ((out.numLines ?? 0) >= wantedLimit || (mode !== "content" && out.numFiles >= wantedLimit));
        if (!isTrimmed && !isHitLimit) {
            return ran;
        }
        const note = "context-fit: Grep output was capped to keep context lean. Narrow path/glob or pass offset/head_limit for more.";
        const nextResult = isTrimmed ? { ...out, content } : out;
        return { ...ran, result: nextResult, context: [...(ran.context ?? []), note] };
    });

    on("session.append", { door: "tool-result" }, async ($, e, next) => {
        if (e.origin.kind !== "tool" || e.origin.tool !== "WebFetch") {
            return next(e);
        }
        const content = [...e.message.content];
        for (const [index, block] of content.entries()) {
            if (block.type !== "tool_result" || block.is_error || typeof block.content !== "string") {
                continue;
            }
            const text = block.content;
            const open = "\n<fetched-web-content>\n";
            const close = "\n</fetched-web-content>";
            const start = text.indexOf(open);
            if (!text.startsWith("Fetched ") || start < 0 || !text.endsWith(close)) {
                continue;
            }
            const body = text.slice(start + open.length, -close.length);
            const limit = scale(await getFill($), 12000, 6000);
            if (body.length <= limit + 1000) {
                continue;
            }
            const saved = await saveFull($, `fetch-${e.uuid}-${index}`, text);
            if (saved) {
                const head = cutText(body, Math.floor(limit * 0.75));
                const tail = body.slice(-Math.floor(limit * 0.25));
                const preview = `${head}\n... [page shortened] ...\n${tail}`;
                content[index] = { ...block, content: `${text.slice(0, start)}${open}${preview}${close}\nFull page: ${saved}` };
            }
        }
        return next({ ...e, message: { ...e.message, content } });
    });

    on("tool.call", { tool: "Bash" }, async ($, e, next) => {
        const ran = await next(e);
        if (e.agentId || e.run_in_background || ran.deny !== undefined || ran.isError) {
            return ran;
        }
        const out = ran.result;
        if (out.isImage || out.persistedOutputPath || out.backgroundTaskId) {
            return ran;
        }
        const cleanStdout = cleanOutput(out.stdout);
        const cleanStderr = cleanOutput(out.stderr);
        const total = cleanStdout.length + cleanStderr.length;
        const fill = await getFill($);
        const isCode = isCodeView(e.command);
        const room = getRoom(fill, isCode);
        const limit = Math.min(room, isCode ? scale(fill, 6200, 4200) : scale(fill, 2400, 1500));
        if (total <= Math.min(limit + 1300, room + 160)) {
            spent += total;
            if (cleanStdout !== out.stdout || cleanStderr !== out.stderr) {
                return { ...ran, result: { ...out, stdout: cleanStdout, stderr: cleanStderr } };
            }
            return ran;
        }
        spent += limit;
        const saved = out.rawOutputPath ?? (await saveFull($, e.tool_use_id, [out.stdout, out.stderr].filter(Boolean).join("\n")));
        if (!saved) {
            return ran;
        }
        const errorRoom = Math.min(cleanStderr.length, limit - Math.min(cleanStdout.length, 400), Math.max(600, Math.round(limit * cleanStderr.length / total)));
        const stdout = isCode ? cutText(cleanStdout, limit - errorRoom) : trim(cleanStdout, limit - errorRoom);
        const stderr = trim(cleanStderr, errorRoom);
        const note = isCode
            ? `context-fit: showed the first ${stdout.split("\n").length} of ${cleanStdout.split("\n").length} output lines; continue from there, don't repeat them. Full output: ${saved}`
            : `context-fit: trimmed ${total} chars; full output: ${saved}`;
        return { ...ran, result: { ...out, stdout, stderr }, context: [...(ran.context ?? []), note] };
    });

    on("agent.spawn", async ($, e, next) => {
        if (e.fork) {
            return next(e);
        }
        const updates: { model?: string; prompt?: string } = {};
        if (!e.model && e.subagentType === "general-purpose" && isLookup(e.prompt) && !(await $.env.get("ANTHROPIC_BASE_URL"))) {
            updates.model = "haiku";
        }
        if (e.prompt && !hasBudgetNote(e.prompt)) {
            const cap = scale(await getFill($), 2500, 1500);
            updates.prompt = `${e.prompt}\n\n[Budget: keep the final reply under ${cap} chars; use compact bullets with exact paths and line numbers, no raw file dumps.]`;
        }
        return updates.model || updates.prompt ? next({ ...e, ...updates }) : next(e);
    });
};
