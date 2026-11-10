import { test } from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { promisify } from "node:util";
import { createContext, SourceTextModule, SyntheticModule } from "node:vm";

const source = await readFile(new URL("./extension.mjs", import.meta.url), "utf8");

async function fixture({ tracked = true, saveFails = false, signalFails = false, nameFails = false } = {}) {
    const calls = [];
    const logs = [];
    let options;
    const execFile = () => {};
    execFile[promisify.custom] = async (...args) => {
        calls.push(args);
        if (saveFails) throw new Error("Cannot save stash");
        return { stdout: "" };
    };
    const context = createContext({
        process: {
            env: tracked ? {
                COPILOT_GUAKE_RECOVERY_HELPER: "/recovery-helper",
                COPILOT_GUAKE_LAUNCH_ID: "launch-token",
            } : {},
            cwd: () => "/initial-directory",
            ppid: 4242,
            kill: (pid, signal) => {
                calls.push(["signal", pid, signal]);
                if (signalFails) throw new Error("Cannot signal Copilot");
            },
        },
    });
    const modules = {
        "@github/copilot-sdk/extension": {
            joinSession: async (config) => {
                options = config;
                return {
                    log: async (message) => logs.push(message),
                    rpc: {
                        name: { get: async () => {
                            if (nameFails) throw new Error("No name available");
                            return { name: "Login task" };
                        } },
                    },
                };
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
    return {
        calls, logs, hooks: options.hooks,
        stash: (args = "") => options.commands[0].handler({
            sessionId: "current-session", args,
        }),
    };
}

test("stash saves exact session and working directory before requesting exit", async () => {
    const { calls, stash, hooks } = await fixture();
    await hooks.onSessionStart({ workingDirectory: "/resumed-directory" });
    await hooks.onUserPromptSubmitted({ workingDirectory: "/current-directory" });
    await stash();
    assert.deepEqual(structuredClone(calls), [
        ["/recovery-helper", [
            "stash", "launch-token", "current-session", "/current-directory", "Login task",
        ], { timeout: 5000 }],
        ["signal", 4242, "SIGTERM"],
    ]);
});

test("stash accepts a label even when the session name is unavailable", async () => {
    const { calls, stash } = await fixture({ nameFails: true });
    await stash("  Continue login debugging  ");
    assert.equal(calls[0][1].at(-1), "Continue login debugging");
});

test("a failed save leaves Copilot and the tab open", async () => {
    const { calls, logs, stash } = await fixture({ saveFails: true });
    await stash();
    assert.equal(calls.length, 1);
    assert.match(logs[0], /Cannot save stash/);
});

test("failure to signal the owning CLI cancels automatic tab closing", async () => {
    const { calls, logs, stash } = await fixture({ signalFails: true });
    await stash();
    assert.deepEqual(structuredClone(calls[2]), [
        "/recovery-helper", ["unstash", "launch-token"], { timeout: 5000 },
    ]);
    assert.match(logs[0], /Cannot signal Copilot/);
});

test("outside Guake stash explains the requirement without exiting", async () => {
    const { calls, logs, stash } = await fixture({ tracked: false });
    await stash();
    assert.equal(calls.length, 0);
    assert.match(logs[0], /Guake tab/);
});
