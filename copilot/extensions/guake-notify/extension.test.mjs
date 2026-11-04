import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFile } from "node:fs/promises";
import { promisify } from "node:util";
import { createContext, SourceTextModule, SyntheticModule } from "node:vm";

const source = await readFile(new URL("./extension.mjs", import.meta.url), "utf8");

async function fixture(stdout = "(3,)\n", error = null) {
    const calls = [];
    const notifications = [];
    const handlers = new Map();
    let hooks;
    const execFile = () => {};
    execFile[promisify.custom] = async (...args) => {
        calls.push(args);
        if (error) throw error;
        return { stdout };
    };
    const context = createContext({});
    const modules = {
        "@github/copilot-sdk/extension": {
            joinSession: async (options) => {
                hooks = options.hooks;
                return {
                    on: (type, handler) => handlers.set(type, handler),
                    rpc: { name: { get: async () => ({ name: "Session's $(exit 1)" }) } },
                };
            },
        },
        "node:child_process": {
            execFile,
            spawn: (...args) => {
                notifications.push(args);
                return { unref() {} };
            },
        },
        "node:util": { promisify },
    };
    const extension = new SourceTextModule(source, { context });
    await extension.link((specifier) => {
        const exports = modules[specifier];
        return new SyntheticModule(Object.keys(exports), function () {
            for (const [key, value] of Object.entries(exports)) this.setExport(key, value);
        }, { context });
    });
    await extension.evaluate();
    await hooks.onSessionStart();
    handlers.get("user.message")();
    await handlers.get("session.idle")({});
    return { calls, script: notifications[0][1][1] };
}

test("queries and switches tabs over D-Bus without launching Guake", async () => {
    const { calls, script } = await fixture();
    assert.deepEqual(structuredClone(calls), [[
        "gdbus", [
            "call", "--session",
            "--dest", "org.guake3.RemoteControl",
            "--object-path", "/org/guake3/RemoteControl",
            "--timeout", "2",
            "--method", "org.guake3.RemoteControl.get_selected_tab",
        ],
    ]]);
    const output = execFileSync("bash", ["-c", `
        notify-send() { printf '0\\n'; }
        gdbus() { printf '%s\\n' "$*"; }
        ${script}
    `], { encoding: "utf8" });
    assert.match(output, /--method org\.guake3\.RemoteControl\.show_from_remote\n/);
    assert.match(output, /--method org\.guake3\.RemoteControl\.select_tab 3\n/);
    assert.equal(output.trim().split("\n").length, 2);
});

test("an unavailable Guake service leaves a notification without a tab action", async () => {
    const { calls, script } = await fixture("", new Error("ServiceUnknown"));
    assert.equal(calls.length, 1);
    assert.doesNotMatch(script, /--action|gdbus|\bguake\b/);
    assert.match(script, /notify-send/);
});

test("invalid or negative tab indices cannot become shell commands", async () => {
    for (const stdout of ["", "(-1,)", "(3,); exit 1", "(uint32 3,)"]) {
        const { script } = await fixture(stdout);
        assert.doesNotMatch(script, /--action|select_tab/);
    }
});

test("dismissing the notification does not switch tabs", async () => {
    const { script } = await fixture("(0,)");
    const output = execFileSync("bash", ["-c", `
        notify-send() { return 0; }
        gdbus() { printf 'unexpected tab switch\\n'; }
        ${script}
    `], { encoding: "utf8" });
    assert.equal(output, "");
});
