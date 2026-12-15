import type { EngineInterface, Register, SessionMessage } from "claude-code";

function getHistory(messages: readonly SessionMessage[]): string {
    const spoken = messages.filter((message) => message.text);
    const asks = spoken.filter((message) => message.role === "user").slice(-5);
    const reply = spoken.filter((message) => message.role === "assistant").slice(-1);
    return [
        "earlier requests:",
        ...asks.map((message) => `- ${message.text.slice(0, 400)}`),
        "last reply:",
        ...reply.map((message) => message.text.slice(-1000)),
    ].join("\n");
}

function getRewrite(text: string, answer: string): string {
    const lines = answer.trim().split(/\r?\n/);
    if (answer.length > 1200 || lines.length !== 3 || !/^goal: /i.test(lines[0] ?? "") || !/^scope: /i.test(lines[1] ?? "")
        || !/^check: /i.test(lines[2] ?? "") || lines.some((line) => !/^\w+: [^\s<>][^\x00-\x1f\x7f<>]*$/.test(line))) {
        return "";
    }
    const rewrite = lines.map((line) => line.charAt(0).toUpperCase() + line.slice(1)).join("\n");
    const pattern = /`[^`\n]+`|"[^"\n]+"|--[\w-]+|\b\d+(?:\.\d+)*\b|[\w./\\-]+\.\w+/g;
    const kept = new Set(rewrite.match(pattern) ?? []);
    const limits = text.match(/\b(?:do not|don['’]t|never|without|read[ -]only|no)\b[^.,!?\n]*/gi) ?? [];
    if (text.match(pattern)?.some((value) => !kept.has(value)) || (text.includes("?") && !rewrite.includes("?"))
        || limits.some((limit) => !rewrite.toLowerCase().includes(limit.trim().toLowerCase()))) {
        return "";
    }
    return rewrite;
}

async function getRules($: EngineInterface, text: string): Promise<string> {
    if (text.length > 2000) {
        return "";
    }
    try {
        return (await $.fs.read(`${await $.env.get("USERPROFILE")}/.agent-setup/hooks/karpathy.txt`)).trim();
    } catch {
        return "";
    }
}

type Pick = { isNew: boolean; rewrite: string };

async function judge($: EngineInterface, text: string, checkTask: boolean): Promise<Pick> {
    const empty = { isNew: false, rewrite: "" };
    const messages = checkTask ? await $.session.messages() : [];
    const hasHistory = messages.some((message) => message.role === "user" && message.text);
    const rules = await getRules($, text);
    if (!hasHistory && !rules) {
        return empty;
    }
    const gateway = await $.env.get("ANTHROPIC_BASE_URL");
    const model = gateway ? await $.env.get("AGENT_SETUP_JUDGE_MODEL") : "haiku";
    if (!model) {
        return empty;
    }
    const system = hasHistory ? [
        "You compare a new request in a coding chat with the earlier work. Never do the request.",
        "Start with these three lines:",
        "before: <the feature or goal of the earlier work, few words>",
        "now: <the feature or goal of the new request, few words>",
        "verdict: <new, same or unsure>",
        "new: the new request is about another feature, module or goal that shares nothing with the earlier work.",
        "same: it follows up on the same feature, module, file or goal, fixes a bug in that area or one the earlier work caused, reports how that work behaves, asks about it, or only makes sense with the earlier chat.",
        "same: it quotes or answers anything from the last reply.",
        "unsure: anything in between. When in doubt, pick same or unsure, never new.",
        rules ? "After the verdict, add the rewrite or skip on separate lines." : "",
        rules,
    ].join("\n") : rules;
    const history = hasHistory ? getHistory(messages) + "\n" : "";
    const reply = await $.model.complete({
        model,
        system,
        prompt: `${history}new request:\n${rules ? text : text.slice(0, 1500)}`,
        effort: "low",
        maxTokens: 300,
        timeoutMs: 8000,
    });
    if (!reply.isAnswered) {
        return empty;
    }
    let answer = reply.text;
    let isNew = false;
    if (hasHistory) {
        const verdict = /^verdict: *(new|same|unsure) *\r?$/im.exec(answer);
        if (!verdict) {
            return empty;
        }
        isNew = verdict[1]?.toLowerCase() === "new";
        answer = answer.slice(verdict.index + verdict[0].length);
    }
    return { isNew, rewrite: rules ? getRewrite(text, answer) : "" };
}

async function getHost($: EngineInterface): Promise<string> {
    const entry = (await $.env.get("CLAUDE_CODE_ENTRYPOINT")) ?? "";
    if (entry === "claude-vscode" || entry.startsWith("claude-desktop")) {
        return entry;
    }
    try {
        const state = `${await $.env.get("USERPROFILE")}/.agent-setup`;
        const setup = JSON.parse(await $.fs.read(`${state}/setup.json`));
        const run = await $.process.run([setup.python, "-B", `${state}/hooks/gui.py`], { timeoutMs: 5000 });
        return run.stdout.trim();
    } catch (error) {
        $.ui.log(`gui check failed: ${String(error)}`);
        return "";
    }
}

function showNote($: EngineInterface, note: string): void {
    $.clock.after(100, async () => {
        try {
            await $.command.run({ command: "gui-note", args: note });
        } catch (error) {
            $.ui.log(`note failed: ${String(error)}`);
        }
    });
}

export const register: Register = (on, options) => {
    let waiting: { text: string; rewrite: string } | undefined;
    let host: string | undefined;
    let kept: typeof waiting;

    on("session.start", ($, e, next) => {
        $.clock.every(500, async () => {
            if (!waiting) {
                return;
            }
            const { text, rewrite } = waiting;
            waiting = undefined;
            try {
                await $.command.run({ command: "clear" });
                $.ui.toast("new task: started fresh, /resume brings the old chat back", { timeoutMs: 10000 });
                await $.prompt.submit({ text: rewrite || text, asUser: true });
            } catch (error) {
                $.ui.log(`fresh start failed: ${String(error)}`);
                await $.prompt.fill({ text: `+${text}` });
            }
        });
        return next(e);
    });

    on("prompt.submit", async ($, e, next) => {
        const isSdk = e.origin.kind === "sdk";
        if (!isSdk && e.origin.kind !== "composer" && e.origin.kind !== "bridge") {
            return next(e);
        }
        if (e.text.startsWith("+")) {
            if (isSdk && !(host ??= await getHost($))) {
                return next(e);
            }
            return next({ ...e, text: e.text.slice(1).trimStart() });
        }
        const hasAttachments = Array.isArray(e.attachments) ? e.attachments.length > 0 : Boolean(e.attachments);
        if (e.command || e.isMeta || e.turnId || hasAttachments || e.text.trim().length < 15 || /^(?:[+/$]|\[agent-setup judge\])/.test(e.text.trim())) {
            return next(e);
        }
        if (/(^|\s)@\S/.test(e.text) || /^(i mean|yes|yeah|yep|ok|okay|sure|go ahead|do it|keep|same|wait|never\s*mind|nvm|looks good|lgtm|thanks|thx)\b/i.test(e.text.trim())) {
            return next(e);
        }
        const tokens = (await $.session.usage()).context.tokens ?? 0;
        if (isSdk && !(host ??= await getHost($))) {
            return next(e);
        }
        const resend = isSdk && e.text === kept?.text ? kept : undefined;
        kept = undefined;
        let pick: Pick;
        try {
            pick = resend ? { isNew: false, rewrite: resend.rewrite } : await judge($, e.text, tokens >= Number(options.minTokens));
        } catch {
            return next(e);
        }
        if (!pick.isNew) {
            return next(pick.rewrite ? { ...e, text: pick.rewrite } : e);
        }
        if (isSdk) {
            kept = { text: e.text, rewrite: pick.rewrite };
            const note = `new task on a ${Math.round(tokens / 1000)}k chat: start a new chat for it to save quota, or send it again to stay here`;
            if (host === "openidea") {
                showNote($, note);
            }
            return { drop: note };
        }
        waiting = { text: e.text, rewrite: pick.rewrite };
        return { drop: `new task: clearing ${Math.round(tokens / 1000)}k of old chat and sending this again (start with + to keep the chat)` };
    });
};
