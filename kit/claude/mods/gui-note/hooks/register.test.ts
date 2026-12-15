import { expect, test } from "claude-code/testing";

test("the note is printed as it is", async ($, on) => {
    const names: string[] = [];
    on("session.start", ($, e) => ({ cwd: e.cwd }));
    on("command.register", ($, e) => {
        names.push(`${e.name} ${e.isHidden}`);
        return { value: { name: e.name } };
    });
    await $.session.start({ cwd: "/", surface: "terminal", isInteractive: false });
    const reply = await $.command.run({ command: "gui-note", args: "new task on a 50k chat" });
    expect(names).toEqual(["gui-note true"]);
    expect(reply.text).toBe("new task on a 50k chat");
});
