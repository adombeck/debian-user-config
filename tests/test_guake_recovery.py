"""Guake startup recovery of exact, interrupted Copilot sessions."""

import importlib.machinery
import importlib.util
import json
import os
import pty
import shlex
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
                [str(recovery.WRAPPER)],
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
                    str(recovery.WRAPPER),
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


if __name__ == "__main__":
    unittest.main()
