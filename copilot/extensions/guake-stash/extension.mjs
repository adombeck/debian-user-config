import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { joinSession } from "@github/copilot-sdk/extension";

const execute = promisify(execFile);
const helper = process.env.COPILOT_GUAKE_RECOVERY_HELPER;
const token = process.env.COPILOT_GUAKE_LAUNCH_ID;
let directory = process.cwd();

const session = await joinSession({
    hooks: {
        onSessionStart: async (input) => { directory = input.workingDirectory; },
        onUserPromptSubmitted: async (input) => { directory = input.workingDirectory; },
    },
    commands: [{
        name: "stash",
        description: "Save this session for later and close its Guake tab",
        handler: async (context) => {
            if (!helper || !token) {
                await session.log("/stash requires Copilot launched in a Guake tab.");
                return;
            }
            try {
                const { name } = await session.rpc.name.get().catch(() => ({}));
                await execute(helper, [
                    "stash", token, context.sessionId, directory, context.args.trim() || name || "",
                ], { timeout: 5000 });
                try {
                    const result = await session.rpc.commands.enqueue({ command: "/exit" });
                    if (!result.queued) throw new Error("This session cannot queue /exit");
                } catch (error) {
                    await execute(helper, ["unstash", token], { timeout: 5000 });
                    throw error;
                }
            } catch (error) {
                await session.log(`Could not stash and close this session: ${error.message}`);
            }
        },
    }],
});
