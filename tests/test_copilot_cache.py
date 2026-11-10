"""Tests for the sandbox's shared cache mount keeper."""

import fcntl
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import call, patch

from scripts.cache.service import map_user_namespace

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "scripts/cache/service.py"
MANAGER = ROOT / "scripts/cache/manager.sh"


def wait_for(predicate, process=None):
    deadline = time.monotonic() + 10
    while not predicate():
        if process is not None and process.poll() is not None:
            raise AssertionError(process.communicate(timeout=5)[1])
        if time.monotonic() >= deadline:
            raise AssertionError("Timed out waiting for the cache keeper")
        time.sleep(0.05)


class UserNamespaceMappingTests(unittest.TestCase):
    def test_root_maps_to_caller_and_subordinate_ids_use_first_assigned_range(self):
        with patch("scripts.cache.service.pwd.getpwuid") as account, patch(
            "scripts.cache.service.subprocess.check_output",
            return_value="0: caller 100000 65536\n1: caller 200000 65536\n",
        ) as lookup, patch("scripts.cache.service.subprocess.run") as run:
            account.return_value.pw_name = "caller"
            map_user_namespace(123)
        self.assertEqual(
            lookup.call_args_list,
            [
                call(["/usr/bin/getsubids", "caller"], text=True),
                call(["/usr/bin/getsubids", "-g", "caller"], text=True),
            ],
        )
        self.assertEqual(
            run.call_args_list,
            [
                call([
                    "/usr/bin/newuidmap", "123", "0", str(os.getuid()),
                    "1", "1", "100000", "65536",
                ], check=True),
                call([
                    "/usr/bin/newgidmap", "123", "0", str(os.getgid()),
                    "1", "1", "100000", "65536",
                ], check=True),
            ],
        )

    def test_missing_subordinate_ids_are_rejected_before_mapping(self):
        with patch(
            "scripts.cache.service.subprocess.check_output", return_value="",
        ), patch("scripts.cache.service.subprocess.run") as run, self.assertRaisesRegex(
            RuntimeError, "No subordinate UID range",
        ):
            map_user_namespace(123)
        run.assert_not_called()


class SharedCacheTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="copilot cache ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()
        self.lower = self.root / "host-cache"
        self.lower.mkdir()
        self.upper = self.root / "overlays/xdg-cache/upper"
        self.work = self.upper.parent / "work"
        self.upper.mkdir(parents=True)
        self.work.mkdir()
        self.overlay_args = [
            "--overlay-src",
            str(self.lower),
            "--overlay",
            str(self.upper),
            str(self.work),
            str(self.lower),
        ]
        self.fake_bwrap = self.root / "bwrap"
        self.fake_bwrap.write_text(
            """#!/usr/bin/python3
import json
import os
import sys
import time
from pathlib import Path
args = sys.argv[1:]
fd = int(args[args.index("--info-fd") + 1])
runtime = Path(args[-1])
(runtime / "args.json").write_text(json.dumps(args))
os.write(fd, json.dumps({"child-pid": os.getpid()}).encode())
os.close(fd)
userns_fd = int(args[args.index("--userns-block-fd") + 1])
os.read(userns_fd, 1)
os.close(userns_fd)
if os.environ.get("FAKE_KEEPER_FAIL"):
    sys.exit(7)
(runtime / "mounted").touch()
while True:
    time.sleep(1)
"""
        )
        self.fake_bwrap.chmod(0o755)

    def lease(self):
        lease = (self.runtime / "leases").open("a")
        self.addCleanup(lease.close)
        fcntl.flock(lease, fcntl.LOCK_SH)
        return lease

    def launch_service(self, bwrap=None, fail=False):
        command = ["/usr/bin/python3", str(SERVICE)]
        if bwrap is None:
            # Only replace namespace creation; exercise the actual supervisor.
            command = [
                "/usr/bin/python3",
                "-c",
                """
from unittest.mock import patch
from scripts.cache.service import main
with patch("scripts.cache.service.map_user_namespace"):
    raise SystemExit(main())
""",
            ]
        process = subprocess.Popen(
            [
                *command,
                str(self.runtime),
                str(bwrap or self.fake_bwrap),
                *self.overlay_args,
            ],
            cwd=ROOT,
            env={**os.environ, **({"FAKE_KEEPER_FAIL": "1"} if fail else {})},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.stop_process, process)
        return process

    @staticmethod
    def stop_process(process):
        if process.poll() is None:
            process.terminate()
        try:
            process.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate(timeout=5)

    def ready_pid(self, process):
        pid_file = self.runtime / "namespace.pid"
        wait_for(lambda: pid_file.exists() and pid_file.stat().st_size, process)
        return int(pid_file.read_text())

    def test_keeper_stays_until_last_lease_closes_and_preserves_cache(self):
        first = self.lease()
        second = self.lease()
        cached = self.upper / "cached"
        cached.write_text("persistent")
        process = self.launch_service()
        worker_pid = self.ready_pid(process)
        arguments = json.loads((self.runtime / "args.json").read_text())
        self.assertEqual(arguments.count("--overlay"), 1)
        self.assertIn(str(self.upper), arguments)

        first.close()
        time.sleep(0.4)
        self.assertIsNone(process.poll())
        self.assertTrue((self.runtime / "namespace.pid").exists())

        second.close()
        _, error = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 0, error)
        self.assertFalse(Path(f"/proc/{worker_pid}").exists())
        self.assertFalse((self.runtime / "namespace.pid").exists())
        self.assertFalse((self.runtime / "mounted").exists())
        self.assertEqual(cached.read_text(), "persistent")

        lease = self.lease()
        restarted = self.launch_service()
        self.ready_pid(restarted)
        self.assertEqual(cached.read_text(), "persistent")
        lease.close()
        _, error = restarted.communicate(timeout=10)
        self.assertEqual(restarted.returncode, 0, error)

    def test_shutdown_and_new_client_are_serialized(self):
        lease = self.lease()
        process = self.launch_service()
        self.ready_pid(process)
        with (self.runtime / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            lease.close()
            time.sleep(0.4)
            self.assertIsNone(process.poll())
            replacement = self.lease()
        time.sleep(0.4)
        self.assertIsNone(process.poll())
        replacement.close()
        _, error = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 0, error)

    def test_mount_failure_does_not_publish_ready_state(self):
        self.lease()
        process = self.launch_service(fail=True)
        _, error = process.communicate(timeout=10)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("Shared cache overlays did not mount", error)
        self.assertFalse((self.runtime / "namespace.pid").exists())

    def test_service_termination_cleans_up_worker_and_ready_state(self):
        self.lease()
        process = self.launch_service()
        worker_pid = self.ready_pid(process)
        process.terminate()
        _, error = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 0, error)
        self.assertFalse(Path(f"/proc/{worker_pid}").exists())
        self.assertFalse((self.runtime / "namespace.pid").exists())

    def launch_manager(self):
        self.manager_runtime = self.upper.parent.parent / ".manager"
        process = subprocess.Popen(
            [
                "/usr/bin/bash",
                "-euc",
                """
source "$1"
CACHE_OVERLAY_HOME="$2"
WORKDIR="$3"
USER_ID="$(id -u)"
SCRIPT_DIR="$4"
BWRAP_BIN=/unused/bwrap
SHARED_CACHE_OVERLAY_ARGS=(--overlay-src "$5" --overlay "$2/xdg-cache/upper" "$2/xdg-cache/work" "$5")
SHARED_CACHE_DESTINATIONS=("$5")
TEST_NAMESPACE_PID="$6"
systemd_user() {
    case "$1" in
    is-active) [[ -f "$manager/active" ]] ;;
    stop)
        [[ ! -f "$manager/refuse-stop" ]] || return 1
        rm -f "$manager/active"
        ;;
    show) printf 'loaded\\n' ;;
    esac
}
systemd_run_user() {
    printf '.\\n' >>"$manager/starts"
    : >"$manager/active"
    printf '2' >"$manager/version"
    printf '%s' "$TEST_NAMESPACE_PID" >"$manager/namespace.pid"
}
start_shared_caches
/usr/bin/python3 -c 'import json, sys; print(json.dumps(sys.argv[1:]))' "${SHARED_CACHE_BIND_ARGS[@]}"
/usr/bin/python3 -c 'import json, sys; print(json.dumps(sys.argv[1:]))' "${SHARED_CACHE_NAMESPACE_ARGS[@]}"
printf 'READY\\n'
read -r _
cleanup_shared_caches
""",
                "--",
                str(MANAGER),
                str(self.upper.parent.parent),
                str(self.root),
                str(ROOT / "scripts"),
                str(self.lower),
                str(os.getpid()),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.stop_process, process)
        return process

    def manager_ready(self, process):
        self.assertEqual(
            json.loads(process.stdout.readline()),
            ["--bind", str(self.lower), str(self.lower)],
        )
        namespace_args = json.loads(process.stdout.readline())
        self.assertEqual(
            namespace_args,
            [
                "/usr/bin/nsenter",
                "--target",
                str(os.getpid()),
                "--user",
                "--mount",
                "--preserve-credentials",
                "--root",
                f"--wdns={self.root}",
                "--",
            ],
        )
        self.assertEqual(process.stdout.readline(), "READY\n")
        return namespace_args

    def test_working_directory_is_parsed_as_an_option_not_the_executable(self):
        manager = self.launch_manager()
        namespace_args = self.manager_ready(manager)
        # --help must be parsed before namespace operations, without privileges.
        result = subprocess.run(
            [*namespace_args[:-1], "--help"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        _, error = manager.communicate("\n", timeout=5)
        self.assertEqual(manager.returncode, 0, error)

    def test_concurrent_managers_reuse_one_keeper_and_release_leases_on_exit(self):
        first = self.launch_manager()
        second = self.launch_manager()
        for process in (first, second):
            self.manager_ready(process)
        self.assertEqual((self.manager_runtime / "starts").read_text(), ".\n")
        with (self.manager_runtime / "leases").open("a") as leases:
            with self.assertRaises(BlockingIOError):
                fcntl.flock(leases, fcntl.LOCK_EX | fcntl.LOCK_NB)
            first.kill()
            first.communicate(timeout=5)
            with self.assertRaises(BlockingIOError):
                fcntl.flock(leases, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _, error = second.communicate("\n", timeout=5)
            self.assertEqual(second.returncode, 0, error)
            fcntl.flock(leases, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_dead_keeper_is_not_remounted_while_old_sessions_hold_leases(self):
        first = self.launch_manager()
        self.manager_ready(first)
        (self.manager_runtime / "active").unlink()
        second = self.launch_manager()
        _, error = second.communicate(timeout=5)
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("sessions still hold its mounts", error)
        self.assertEqual((self.manager_runtime / "starts").read_text(), ".\n")
        first.communicate("\n", timeout=5)

        restarted = self.launch_manager()
        self.manager_ready(restarted)
        _, error = restarted.communicate("\n", timeout=5)
        self.assertEqual(restarted.returncode, 0, error)
        self.assertEqual((self.manager_runtime / "starts").read_text(), ".\n.\n")

    def test_failed_stop_does_not_start_a_second_keeper(self):
        first = self.launch_manager()
        self.manager_ready(first)
        first.communicate("\n", timeout=5)
        (self.manager_runtime / "active").unlink()
        (self.manager_runtime / "refuse-stop").touch()
        second = self.launch_manager()
        _, error = second.communicate(timeout=5)
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("could not stop the previous shared cache keeper", error)
        self.assertEqual((self.manager_runtime / "starts").read_text(), ".\n")

    def test_legacy_keeper_is_restarted_before_namespace_entry(self):
        first = self.launch_manager()
        self.manager_ready(first)
        first.communicate("\n", timeout=5)
        (self.manager_runtime / "version").unlink()
        second = self.launch_manager()
        self.manager_ready(second)
        _, error = second.communicate("\n", timeout=5)
        self.assertEqual(second.returncode, 0, error)
        self.assertEqual((self.manager_runtime / "starts").read_text(), ".\n.\n")

    @unittest.skipUnless(
        os.environ.get("COPILOT_TEST_SHARED_CACHES") == "1",
        "set COPILOT_TEST_SHARED_CACHES=1 on a host permitting Bubblewrap user namespaces",
    )
    def test_real_mount_is_shared_between_sandboxes_and_persists_after_restart(self):
        lease = self.lease()
        (self.lower / "host").write_text("host cache")
        process = self.launch_service(bwrap="/usr/bin/bwrap")
        pid = self.ready_pid(process)

        def client(command, extended=False, **kwargs):
            namespaces = ["--unshare-pid"] if extended else ["--unshare-all"]
            return subprocess.Popen(
                [
                    "/usr/bin/nsenter",
                    "--target",
                    str(pid),
                    "--user",
                    "--mount",
                    "--preserve-credentials",
                    "--root",
                    "--wdns=/",
                    "--",
                    "/usr/bin/bwrap",
                    *namespaces,
                    "--die-with-parent",
                    "--sync-fd",
                    str(lease.fileno()),
                    "--ro-bind",
                    "/usr",
                    "/usr",
                    "--ro-bind",
                    "/bin",
                    "/bin",
                    "--ro-bind",
                    "/lib",
                    "/lib",
                    "--ro-bind-try",
                    "/lib64",
                    "/lib64",
                    "--bind",
                    str(self.lower),
                    "/cache",
                    "/usr/bin/bash",
                    "-euc",
                    command,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                pass_fds=(lease.fileno(),),
                **kwargs,
            )

        first = client(
            "printf shared > /cache/new; stat -c %d /cache; read -r _",
            stdin=subprocess.PIPE,
        )
        self.addCleanup(self.stop_process, first)
        device = first.stdout.readline().strip()
        self.assertTrue(device)
        second = client(
            "cat /cache/host; cat /cache/new; stat -c %d /cache",
            extended=True,
        )
        self.addCleanup(self.stop_process, second)
        output, error = second.communicate(timeout=10)
        self.assertEqual(second.returncode, 0, error)
        self.assertEqual(output, f"host cacheshared{device}\n")
        self.assertFalse((self.lower / "new").exists())
        self.assertEqual((self.upper / "new").read_text(), "shared")
        lease.close()
        time.sleep(0.4)
        self.assertIsNone(process.poll())
        first.communicate("\n", timeout=10)
        _, error = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 0, error)

        lease = self.lease()
        process = self.launch_service(bwrap="/usr/bin/bwrap")
        pid = self.ready_pid(process)
        restarted = client("cat /cache/new")
        self.addCleanup(self.stop_process, restarted)
        output, error = restarted.communicate(timeout=10)
        self.assertEqual(restarted.returncode, 0, error)
        self.assertEqual(output, "shared")
        lease.close()
        process.communicate(timeout=10)


if __name__ == "__main__":
    unittest.main()
