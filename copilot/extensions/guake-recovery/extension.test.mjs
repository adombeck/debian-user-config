import { test } from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { promisify } from "node:util";
import { createContext, SourceTextModule, SyntheticModule } from "node:vm";

const source = await readFile(new URL("./extension.mjs", import.meta.url), "utf8");

async function fixture({ tracked = true, startHook = false, fail = false } = {}) {
    const calls = [];
    const errors = [];
    let hooks;
    const execFile = () => {};
    execFile[promisify.custom] = async (...args) => {
        calls.push(args);
        if (fail) throw new Error("Cannot write recovery state");
        return { stdout: "" };
    };
    const context = createContext({
        process: {
            env: tracked ? {
                COPILOT_GUAKE_RECOVERY_HELPER: "/recovery-helper",
                COPILOT_GUAKE_LAUNCH_ID: "launch-token",
            } : {},
            cwd: () => "/launch-directory",
        },
        console: { error: (message) => errors.push(message) },
    });
    const modules = {
        "@github/copilot-sdk/extension": {
            joinSession: async (options) => {
                hooks = options.hooks;
                if (startHook) {
                    await hooks.onSessionStart(
                        { workingDirectory: "/resumed-directory" },
                        { sessionId: "resumed-session" },
                    );
                }
                return { sessionId: "initial-session" };
            },
        },
        "node:child_process": { execFile },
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
    return { calls, errors, hooks };
}

test("records the joined session without needing a user prompt", async () => {
    const { calls } = await fixture();
    assert.deepEqual(structuredClone(calls), [[
        "/recovery-helper",
        ["record", "launch-token", "initial-session", "/launch-directory"],
        { timeout: 5000 },
    ]]);
});

test("resume hook preserves the actual session ID and working directory", async () => {
    const { calls, hooks } = await fixture({ startHook: true });
    assert.equal(calls.length, 1);
    assert.deepEqual(structuredClone(calls[0][1]), [
        "record", "launch-token", "resumed-session", "/resumed-directory",
    ]);
    await hooks.onUserPromptSubmitted(
        { workingDirectory: "/changed-directory" },
        { sessionId: "next-session" },
    );
    assert.deepEqual(structuredClone(calls[1][1]), [
        "record", "launch-token", "next-session", "/changed-directory",
    ]);
});

test("sessions outside a tracked Guake launch do not create recovery records", async () => {
    const { calls, hooks } = await fixture({ tracked: false });
    await hooks.onSessionStart({ workingDirectory: "/project" }, { sessionId: "session" });
    assert.equal(calls.length, 0);
});

test("a recovery write failure does not block the session or user prompt", async () => {
    const { errors, hooks } = await fixture({ fail: true });
    await hooks.onUserPromptSubmitted(
        { workingDirectory: "/project" },
        { sessionId: "session" },
    );
    assert.equal(errors.length, 2);
});
