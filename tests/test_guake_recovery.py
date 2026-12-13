"""Guake startup recovery of exact, interrupted Copilot and Claude sessions."""

import importlib.machinery
import importlib.util
import io
import json
import os
import pty
import select
import shlex
import signal
import subprocess
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

HELPER = Path(__file__).resolve().parents[1] / "scripts/guake-copilot-recovery"
loader = importlib.machinery.SourceFileLoader("guake_recovery", str(HELPER))
spec = importlib.util.spec_from_loader(loader.name, loader)
recovery = importlib.util.module_from_spec(spec)
loader.exec_module(recovery)


class GuakeRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.project = self.home / "project's $(not-a-command)"
        self.project.mkdir()
        environment = patch.dict(os.environ, {"COPILOT_HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("COPILOT_GUAKE_LAUNCH_ID", None)
        self.tab = str(uuid.uuid4())
        self.session = str(uuid.uuid4())
        (self.home / "session-state" / self.session).mkdir(parents=True)

    def start(self):
        return recovery.begin(os.getpid(), self.tab)

    def entries(self):
        with recovery.locked_state() as entries:
            return json.loads(json.dumps(entries))

    def interrupted(self, session=None):
        session = session or self.session
        token = self.start()
        recovery.record(token, session, str(self.project))
        with recovery.locked_state() as entries:
            entries[token]["owner"]["boot"] = "previous-boot"
        return token

    def stashed(self, name="Paused task"):
        token = self.start()
        recovery.stash(token, self.session, str(self.project), name)
        with patch.object(recovery, "close_terminal"):
            recovery.finish(token, os.getpid(), 0)
        return token

    def confirm_resume(self, command):
        words = shlex.split(command)
        token = next(
            word.split("=", 1)[1]
            for word in words
            if word.startswith("COPILOT_GUAKE_LAUNCH_ID=")
        )
        session_id = words[-1]
        with patch.dict(os.environ, {"COPILOT_GUAKE_LAUNCH_ID": token}):
            self.start()
        recovery.record(token, session_id, words[2])

    def test_normal_exit_removes_record_and_late_hooks_cannot_recreate_it(self):
        token = self.start()
        recovery.record(token, self.session, str(self.project))
        recovery.finish(token, os.getpid(), 0)
        recovery.record(token, self.session, str(self.project))
        self.assertEqual(self.entries(), {})

    def test_guake_crash_preserves_record_even_when_wrapper_cleans_up(self):
        guake = {**recovery.owner(os.getpid()), "start": "dead-guake"}
        with patch.object(recovery, "guake_owner", return_value=guake):
            token = self.start()
        recovery.record(token, self.session, str(self.project))
        recovery.finish(token, os.getpid(), 0)
        entry = self.entries()[token]
        self.assertEqual(entry["session_id"], self.session)
        self.assertFalse(recovery.running(entry))

    def test_tab_close_clears_record_while_guake_is_alive(self):
        with patch.object(
            recovery, "guake_owner", return_value=recovery.owner(os.getpid())
        ):
            token = self.start()
        recovery.record(token, self.session, str(self.project))
        recovery.finish(token, os.getpid(), 129)
        self.assertEqual(self.entries(), {})

    def test_guake_owner_finds_terminal_ancestor(self):
        pid = os.getpid()
        identity = recovery.owner(pid)
        original_read = Path.read_text

        def read(path, *args, **kwargs):
            if path == Path(f"/proc/{pid}/comm"):
                return "guake\n"
            return original_read(path, *args, **kwargs)

        with patch.object(Path, "read_text", read):
            self.assertEqual(recovery.guake_owner(pid), identity)

    @unittest.skipIf(os.getuid() == 0, "The Copilot sandbox refuses to run as root")
    def test_wrapper_clears_registration_when_preflight_fails(self):
        master, slave = pty.openpty()
        try:
            environment = {
                **os.environ,
                "HOME": str(self.home / "missing-projects"),
                "GUAKE_TAB_UUID": self.tab,
            }
            process = subprocess.Popen(
                [str(recovery.COPILOT.command[0])],
                env=environment,
                stdin=slave,
                stdout=slave,
                stderr=slave,
            )
            try:
                process.wait(timeout=10)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
        finally:
            os.close(slave)
            os.close(master)
        self.assertEqual(process.returncode, 1)
        self.assertTrue((self.home / "guake-recovery/sessions.json").exists())
        self.assertEqual(self.entries(), {})

    def test_session_switch_tracks_latest_id_and_retires_old_duplicate(self):
        old = self.interrupted()
        token = self.start()
        recovery.record(token, self.session, str(self.project))
        self.assertNotIn(old, self.entries())

        latest = str(uuid.uuid4())
        recovery.record(token, latest, str(self.project))
        self.assertEqual(self.entries()[token]["session_id"], latest)

    def test_restore_reopens_exact_id_through_sandbox_wrapper_once(self):
        token = self.interrupted()
        commands = []

        def reopen(command):
            commands.append(shlex.split(command))
            with patch.dict(os.environ, {"COPILOT_GUAKE_LAUNCH_ID": token}):
                self.assertEqual(self.start(), token)
            recovery.record(token, self.session, str(self.project))

        with patch.object(recovery, "open_tab", side_effect=reopen):
            self.assertEqual(recovery.restore(), 0)
            self.assertEqual(recovery.restore(), 0)
        self.assertEqual(
            commands,
            [
                [
                    "cd",
                    "--",
                    str(self.project),
                    "&&",
                    "exec",
                    "env",
                    f"COPILOT_HOME={self.home}",
                    f"COPILOT_GUAKE_LAUNCH_ID={token}",
                    str(recovery.COPILOT.command[0]),
                    "--resume",
                    self.session,
                ]
            ],
        )

    def test_live_launch_is_not_restored_but_reused_pid_identity_is(self):
        token = self.start()
        recovery.record(token, self.session, str(self.project))
        with patch.object(recovery, "open_tab") as reopen:
            self.assertEqual(recovery.restore(), 0)
            reopen.assert_not_called()
        with recovery.locked_state() as entries:
            entries[token]["owner"]["start"] = "different-process-start"
        self.assertFalse(recovery.running(self.entries()[token]))

    def test_failed_guake_call_keeps_recovery_record(self):
        token = self.interrupted()
        with (
            patch.object(
                recovery, "open_tab", side_effect=OSError("Guake unavailable")
            ),
            patch("sys.stderr"),
        ):
            self.assertEqual(recovery.restore(), 1)
        self.assertEqual(self.entries()[token]["session_id"], self.session)

    def test_failed_resume_before_extension_load_remains_recoverable(self):
        token = self.interrupted()
        with patch.dict(os.environ, {"COPILOT_GUAKE_LAUNCH_ID": token}):
            self.start()
        recovery.finish(token, os.getpid(), 1)
        self.assertEqual(self.entries()[token]["session_id"], self.session)
        self.assertFalse(recovery.running(self.entries()[token]))

    def test_missing_session_does_not_prevent_other_sessions_from_restoring(self):
        missing = str(uuid.uuid4())
        missing_token = self.interrupted(missing)
        token = self.interrupted()
        calls = []

        def reopen(command):
            calls.append(command)
            with patch.dict(os.environ, {"COPILOT_GUAKE_LAUNCH_ID": token}):
                self.start()
            recovery.record(token, self.session, str(self.project))

        with (
            patch.object(recovery, "open_tab", side_effect=reopen),
            patch("sys.stderr"),
        ):
            self.assertEqual(recovery.restore(), 1)
        self.assertEqual(len(calls), 1)
        self.assertIn(missing_token, self.entries())

    def test_concurrent_launches_do_not_lose_each_others_records(self):
        def launch(_):
            return subprocess.check_output(
                [str(HELPER), "start", str(os.getpid()), self.tab],
                text=True,
            ).strip()

        with ThreadPoolExecutor(max_workers=4) as executor:
            tokens = list(executor.map(launch, range(8)))
        self.assertEqual(set(self.entries()), set(tokens))

    def test_stash_saves_exact_session_before_closing_and_skips_auto_restore(self):
        token = self.start()
        recovery.stash(token, self.session, str(self.project), "Investigate login")

        def closed(pid):
            entry = self.entries()[token]
            self.assertEqual(entry["session_id"], self.session)
            self.assertEqual(entry["cwd"], str(self.project))
            self.assertEqual(entry["name"], "Investigate login")
            self.assertIsNone(entry["owner"])
            self.assertNotIn("close_requested", entry)

        with patch.object(recovery, "close_terminal", side_effect=closed) as close:
            recovery.finish(token, os.getpid(), 0)
            close.assert_called_once_with(os.getpid())
        with patch.object(recovery, "open_tab") as reopen:
            self.assertEqual(recovery.restore(), 0)
            reopen.assert_not_called()

    def test_pop_reopens_newest_stash_in_saved_directory_without_exec(self):
        older = self.stashed("Older task")
        self.session = str(uuid.uuid4())
        (self.home / "session-state" / self.session).mkdir()
        newest = self.stashed("Newer task")

        def reopen(command):
            self.assertTrue(
                command.startswith(f"cd -- {shlex.quote(str(self.project))} && env ")
            )
            self.assertNotIn("exec", shlex.split(command))
            self.assertEqual(shlex.split(command)[-2:], ["--resume", self.session])
            self.assertIn("stashed_at", self.entries()[newest])
            self.confirm_resume(command)

        with patch.object(recovery, "open_tab", side_effect=reopen) as opened:
            self.assertEqual(recovery.pop_stash(), 0)
            opened.assert_called_once()
        self.assertIn("stashed_at", self.entries()[older])
        self.assertNotIn("stashed_at", self.entries()[newest])

    def test_selected_stash_can_be_older_than_latest(self):
        older = self.stashed("Older task")
        self.session = str(uuid.uuid4())
        (self.home / "session-state" / self.session).mkdir()
        newest = self.stashed("Newer task")
        with (
            patch.object(recovery, "choose_stash", return_value=older) as choose,
            patch.object(recovery, "open_tab", side_effect=self.confirm_resume),
        ):
            self.assertEqual(recovery.pop_stash(select=True), 0)
        self.assertEqual(
            [token for token, _ in choose.call_args.args[0]], [newest, older]
        )
        self.assertNotIn("stashed_at", self.entries()[older])
        self.assertIn("stashed_at", self.entries()[newest])

    def test_failed_or_unconfirmed_pop_preserves_stash(self):
        token = self.stashed()
        with (
            patch.object(
                recovery, "open_tab", side_effect=OSError("Guake unavailable")
            ),
            self.assertRaises(OSError),
        ):
            recovery.pop_stash()
        with (
            patch.object(recovery, "open_tab"),
            patch.object(recovery.time, "monotonic", side_effect=[0, 31]),
            self.assertRaises(TimeoutError),
        ):
            recovery.pop_stash()
        with patch.dict(os.environ, {"COPILOT_GUAKE_LAUNCH_ID": token}):
            self.start()
        with patch.object(recovery, "close_terminal") as close:
            recovery.finish(token, os.getpid(), 1)
            close.assert_not_called()
        self.assertIn("stashed_at", self.entries()[token])
        self.assertFalse(recovery.running(self.entries()[token]))

    def test_missing_saved_directory_does_not_open_tab_or_remove_stash(self):
        token = self.stashed()
        self.project.rmdir()
        with patch.object(recovery, "open_tab") as reopen:
            with self.assertRaises(ValueError):
                recovery.pop_stash()
            reopen.assert_not_called()
        self.assertIn("stashed_at", self.entries()[token])

    def test_picker_cancellation_preserves_stash(self):
        token = self.stashed()
        with (
            patch.object(recovery.shutil, "which", return_value="/usr/bin/fzf"),
            patch.object(
                recovery.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 130, stdout=""),
            ),
            patch.object(recovery, "open_tab") as reopen,
        ):
            self.assertEqual(recovery.pop_stash(select=True), 0)
            reopen.assert_not_called()
        self.assertIn("stashed_at", self.entries()[token])

    def test_picker_selects_fzf_result_or_numbered_fallback(self):
        token = self.stashed()
        stashed = [(token, self.entries()[token])]
        with (
            patch.object(recovery.shutil, "which", return_value="/usr/bin/fzf"),
            patch.object(
                recovery.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(
                    [], 0, stdout="1\tPaused task\t/project\n"
                ),
            ),
        ):
            self.assertEqual(recovery.choose_stash(stashed), token)
        with (
            patch.object(recovery.shutil, "which", return_value=None),
            patch("builtins.input", return_value="1"),
            patch("builtins.print"),
        ):
            self.assertEqual(recovery.choose_stash(stashed), token)

    def test_unknown_stash_launch_is_rejected(self):
        with self.assertRaises(ValueError):
            recovery.stash(str(uuid.uuid4()), self.session, str(self.project), "")
        self.assertEqual(self.entries(), {})

    def test_close_only_signals_this_launchs_terminal_shell(self):
        guake = {"pid": 42}
        with (
            patch.object(recovery.os, "getsid", return_value=100),
            patch.object(recovery, "guake_owner", return_value=guake),
            patch.object(recovery, "owner", return_value={"pid": 100}),
            patch.object(recovery.os, "kill") as kill,
        ):
            recovery.close_terminal(200)
            kill.assert_called_once_with(100, signal.SIGHUP)
        with (
            patch.object(recovery.os, "getsid", return_value=100),
            patch.object(recovery, "guake_owner", side_effect=[guake, None]),
            patch.object(recovery.os, "kill") as kill,
        ):
            with self.assertRaises(ValueError):
                recovery.close_terminal(200)
            kill.assert_not_called()
        with (
            patch.object(recovery.os, "getsid", return_value=200),
            patch.object(recovery.os, "kill") as kill,
        ):
            recovery.close_terminal(200)
            kill.assert_not_called()

    def test_invalid_session_id_cannot_become_a_restore_command(self):
        token = self.start()
        with self.assertRaises(ValueError):
            recovery.record(token, "$(arbitrary-command)", str(self.project))
        self.assertIsNone(self.entries()[token]["session_id"])

    def test_corrupt_state_is_not_silently_discarded(self):
        directory = self.home / "guake-recovery"
        directory.mkdir()
        state = directory / "sessions.json"
        state.write_text("partial state")
        with self.assertRaises(ValueError):
            self.start()
        self.assertEqual(state.read_text(), "partial state")


class ClaudeRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.project = self.home / "projects/example"
        self.project.mkdir(parents=True)
        environment = patch.dict(os.environ, {"HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        for name in ("COPILOT_HOME", "COPILOT_GUAKE_LAUNCH_ID", "CLAUDE_PROJECT_DIR",
                     "CLAUDE_GUAKE_LAUNCH_ID", "GUAKE_TAB_UUID"):
            os.environ.pop(name, None)
        self.tab = str(uuid.uuid4())
        self.session = str(uuid.uuid4())

    def start(self, agent=recovery.CLAUDE):
        return recovery.begin(os.getpid(), self.tab, agent)

    def entries(self):
        with recovery.locked_state(recovery.CLAUDE) as entries:
            return json.loads(json.dumps(entries))

    def transcript(self):
        directory = self.home / ".claude/projects/-example"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{self.session}.jsonl").touch()

    def hook(self, token, cwd):
        data = json.dumps({"session_id": self.session, "cwd": str(cwd)})
        with patch.dict(os.environ, {"CLAUDE_GUAKE_LAUNCH_ID": token}):
            recovery.record_hook(io.StringIO(data))

    def interrupted(self, agent=recovery.CLAUDE):
        token = self.start(agent)
        recovery.record(token, self.session, str(self.project), agent=agent)
        with recovery.locked_state(agent) as entries:
            entries[token]["owner"]["boot"] = "previous-boot"
        return token

    def test_hook_records_the_project_directory_not_the_current_one(self):
        token = self.start()
        with patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.project)}):
            self.hook(token, self.project / "subdirectory")
        entry = self.entries()[token]
        self.assertEqual(entry["session_id"], self.session)
        self.assertEqual(entry["cwd"], str(self.project))

    def test_restore_resumes_both_agents_in_the_order_they_were_opened(self):
        self.transcript()
        (self.home / ".copilot/session-state" / self.session).mkdir(parents=True)
        claude = self.interrupted()
        copilot = self.interrupted(recovery.COPILOT)
        commands = []

        def reopen(command):
            words = shlex.split(command)
            commands.append(words)
            for agent, token in ((recovery.CLAUDE, claude), (recovery.COPILOT, copilot)):
                if f"{agent.launch_variable}={token}" in words:
                    with patch.dict(os.environ, {agent.launch_variable: token}):
                        self.start(agent)

        with patch.object(recovery, "open_tab", side_effect=reopen):
            self.assertEqual(recovery.restore((recovery.COPILOT, recovery.CLAUDE)), 0)
        self.assertEqual(
            commands[0],
            [
                "cd", "--", str(self.project), "&&", "exec", "env",
                f"CLAUDE_GUAKE_LAUNCH_ID={claude}",
                recovery.CLAUDE.command[0], "--resume", self.session,
            ],
        )
        self.assertIn(str(recovery.COPILOT.command[0]), commands[1])

    def test_conversation_without_a_transcript_is_forgotten(self):
        self.interrupted()
        with patch.object(recovery, "open_tab") as reopen:
            self.assertEqual(recovery.restore((recovery.CLAUDE,)), 0)
            reopen.assert_not_called()
        self.assertEqual(self.entries(), {})

    def test_directory_with_control_characters_is_not_typed_into_a_terminal(self):
        self.transcript()
        self.project = self.home / "projects/evil\x03dir"
        self.project.mkdir()
        self.interrupted()
        with (
            patch.object(recovery, "open_tab") as reopen,
            patch("sys.stderr"),
        ):
            self.assertEqual(recovery.restore((recovery.CLAUDE,)), 1)
            reopen.assert_not_called()

    def test_unsandboxed_records_are_kept_out_of_the_sandbox_and_resume_unsandboxed(self):
        self.transcript()
        token = self.interrupted(recovery.UNSANDBOXED)
        self.assertEqual(self.entries(), {})
        commands = []

        def reopen(command):
            commands.append(shlex.split(command))
            with patch.dict(os.environ, {"CLAUDE_GUAKE_LAUNCH_ID": token}):
                self.start(recovery.UNSANDBOXED)

        with patch.object(recovery, "open_tab", side_effect=reopen):
            self.assertEqual(recovery.restore((recovery.CLAUDE, recovery.UNSANDBOXED)), 0)
        self.assertEqual(
            commands[0][-5:],
            [f"CLAUDE_GUAKE_LAUNCH_ID={token}", str(HELPER), "run", "--resume", self.session],
        )

    def test_only_interactive_conversations_are_tracked(self):
        for arguments in ([], ["--resume"], ["fix the update script"], ["--model", "opus"]):
            self.assertTrue(recovery.trackable(arguments), arguments)
        for arguments in (["update"], ["mcp", "list"], ["-p", "hi"], ["--version"]):
            self.assertFalse(recovery.trackable(arguments), arguments)

    @unittest.skipIf(os.getuid() == 0, "Needs an unprivileged launcher")
    def test_wrapper_tracks_the_launch_until_it_ends(self):
        """Run the real wrapper with a stand-in for bwrap and Claude."""
        binaries = self.home / ".local/bin"
        binaries.mkdir(parents=True)
        # Stands in for the sandbox: reports the session like the hook would.
        (binaries / "bwrap").write_text(
            "#!/bin/sh\n"
            'while [ "$1" != --setenv ] || [ "$2" != CLAUDE_GUAKE_LAUNCH_ID ]; do shift; done\n'
            f'echo \'{{"session_id": "{self.session}", "cwd": "{self.project}"}}\' |\n'
            f'    CLAUDE_GUAKE_LAUNCH_ID="$3" "{HELPER}" --agent claude hook\n'
            'echo ready\n'
            'read -r answer && exit "$answer"\n'
        )
        for name in ("claude", "claude.real"):
            (binaries / name).write_text("#!/bin/sh\n")
        for binary in binaries.iterdir():
            binary.chmod(0o755)
        environment = {
            "HOME": str(self.home),
            "PATH": f"{binaries}:/usr/bin:/bin",
            "GUAKE_TAB_UUID": self.tab,
        }
        for ending, kept in (("0", False), ("1", False), (signal.SIGTERM, True)):
            with self.subTest(ending=ending):
                master, slave = pty.openpty()
                process = subprocess.Popen(
                    [recovery.CLAUDE.command[0]],
                    env=environment,
                    cwd=self.project,
                    stdin=slave,
                    stdout=slave,
                    stderr=slave,
                    start_new_session=True,
                )
                os.close(slave)
                try:
                    output = b""
                    while b"ready" not in output:
                        self.assertTrue(select.select([master], [], [], 10)[0], output)
                        output += os.read(master, 1024)
                        if b"Press Enter" in output and b"ready" not in output:
                            os.write(master, b"\n")
                            output = output.replace(b"Press Enter", b"")
                    (token, entry), = self.entries().items()
                    self.assertEqual(entry["session_id"], self.session)
                    self.assertEqual(entry["owner"]["pid"], process.pid)
                    if ending == signal.SIGTERM:
                        os.killpg(process.pid, ending)
                    else:
                        os.write(master, f"{ending}\n".encode())
                    status = process.wait(timeout=10)
                finally:
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait(timeout=5)
                    os.close(master)
                self.assertEqual(status, 143 if kept else int(ending))
                self.assertEqual(token in self.entries(), kept)


if __name__ == "__main__":
    unittest.main()
