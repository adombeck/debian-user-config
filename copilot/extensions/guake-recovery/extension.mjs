import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { joinSession } from "@github/copilot-sdk/extension";

const execute = promisify(execFile);
const helper = process.env.COPILOT_GUAKE_RECOVERY_HELPER;
const token = process.env.COPILOT_GUAKE_LAUNCH_ID;
let registered = false;

async function record(sessionId, directory) {
    if (!helper || !token) return;
    try {
        await execute(helper, ["record", token, sessionId, directory], { timeout: 5000 });
        registered = true;
    } catch (error) {
        console.error(`Could not record this Copilot session for Guake recovery: ${error.message}`);
    }
}

const session = await joinSession({
    hooks: {
        onSessionStart: async (input, invocation) => {
            await record(invocation.sessionId, input.workingDirectory);
        },
        onUserPromptSubmitted: async (input, invocation) => {
            await record(invocation.sessionId, input.workingDirectory);
        },
    },
});

if (!registered) {
    await record(session.sessionId, process.cwd());
}
