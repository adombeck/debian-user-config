"""Opt-in integration checks for a running private Copilot LXD service."""

import json
import os
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from scripts.lxd.service import run


class PrivateLXDLauncherTests(unittest.TestCase):
    def test_profiled_launcher_creates_user_namespace_before_bubblewrap(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            launcher = root / "copilot-lxd-bwrap"
            with patch.object(Path, "resolve", return_value=Path("/snap/lxd/123")), patch.object(
                Path, "read_text", return_value="0::/test/supervisor\n",
            ), patch(
                "scripts.lxd.service.subprocess.Popen", side_effect=RuntimeError("launch captured"),
            ) as popen, self.assertRaisesRegex(RuntimeError, "launch captured"):
                run(root, root, root, launcher, Path("/usr/bin/bwrap"))
            command = popen.call_args.args[0]
            start = command.index(str(launcher))
            self.assertEqual(
                command[start:start + 6],
                [
                    str(launcher), "--user", "--map-root-user",
                    "--map-users=auto", "--map-groups=auto", "--cgroup",
                ],
            )
            self.assertGreater(command.index("/usr/bin/bwrap"), start)
            self.assertNotIn("/usr/bin/unshare", command)

    def cleanup(self, load_state="not-found", stop_status=1):
        manager = Path(__file__).resolve().parents[1] / "scripts/lxd/manager.sh"
        with tempfile.TemporaryDirectory() as directory:
            return subprocess.run(
                [
                    "/usr/bin/bash", "-euc", """
source "$1"
exec {PRIVATE_LXD_LOCK_FD}>"$2/lock"
exec {PRIVATE_LXD_LEASE_FD}>"$2/leases"
flock -s "$PRIVATE_LXD_LEASE_FD"
systemd_user() {
    if [[ "$1" == stop ]]; then
        return "$STOP_STATUS"
    fi
    printf '%s\\n' "$LOAD_STATE"
}
cleanup_private_lxd
""",
                    "--", str(manager), directory,
                ],
                env={**os.environ, "LOAD_STATE": load_state, "STOP_STATUS": str(stop_status)},
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )

    def test_cleanup_of_collected_unit_does_not_warn(self):
        result = self.cleanup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

    def test_cleanup_stop_failure_for_loaded_unit_warns(self):
        result = self.cleanup(load_state="loaded")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("could not stop the private LXD service", result.stderr)

    def test_successful_cleanup_does_not_warn(self):
        result = self.cleanup(load_state="loaded", stop_status=0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")


class SnapcraftLauncherTests(unittest.TestCase):
    def launch(self, environment):
        launcher = Path(__file__).resolve().parents[1] / "scripts/lxd/snapcraft"
        result = subprocess.run(
            [
                "/usr/bin/bash",
                "-euc",
                """
exec() {
    printf '%s\\n' "$HOME" "${XDG_CACHE_HOME-}" "$PATH" "$@"
}
source "$1" --version
""",
                "--",
                str(launcher),
            ],
            env={"PATH": "/usr/bin:/bin", **environment},
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        return result.stdout.splitlines()

    def test_managed_launcher_keeps_container_home_without_host_config(self):
        home, cache, path, command, argument = self.launch(
            {"CRAFT_MANAGED_MODE": "1", "HOME": "/root", "XDG_CACHE_HOME": "/cache"}
        )
        self.assertEqual(home, "/root")
        self.assertEqual(cache, "/cache")
        self.assertEqual(path.split(":")[0], "/snap/snapcraft/current/libexec/snapcraft")
        self.assertEqual(command, "/snap/snapcraft/current/bin/snapcraft")
        self.assertEqual(argument, "--version")

    def test_host_launcher_keeps_snapcraft_state_private(self):
        home, cache, _, _, _ = self.launch(
            {"HOME": "/home/user", "COPILOT_SNAPCRAFT_HOME": "/private/snapcraft"}
        )
        self.assertEqual(home, "/private/snapcraft")
        self.assertEqual(cache, "/private/snapcraft/.cache")


@unittest.skipUnless(
    os.environ.get("COPILOT_TEST_PRIVATE_LXD") == "1",
    "set COPILOT_TEST_PRIVATE_LXD=1 while the private service is running",
)
class PrivateLXDTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        expected = Path.home() / ".local/share/copilot-lxd"
        if Path(os.environ.get("LXD_DIR", "")) != expected:
            raise RuntimeError("These tests must not connect to the host LXD service")
        cls.name = f"copilot-isolation-{uuid.uuid4().hex[:12]}"
        cls.lxc("init", "ubuntu:24.04", cls.name)
        cls.addClassCleanup(cls.lxc, "delete", "--force", cls.name)
        try:
            cls.lxc("start", cls.name)
        except RuntimeError as error:
            log = cls.lxc("info", "--show-log", cls.name).stdout
            raise RuntimeError(f"{error}\n{log}") from error

    @staticmethod
    def lxc(*args, check=True, input=None):
        result = subprocess.run(
            ["/snap/lxd/current/bin/lxc", *args],
            capture_output=True,
            text=True,
            check=False,
            timeout=90,
            input=input,
        )
        if check and result.returncode:
            raise RuntimeError(f"lxc {args!r}: {result.stderr}")
        return result

    def test_root_and_apparmor_stay_confined(self):
        mapping = self.lxc(
            "exec", self.name, "--", "cat", "/proc/self/uid_map"
        ).stdout.splitlines()
        self.assertEqual(mapping[0].split(), ["0", str(os.getuid()), "1"])
        state = json.loads(
            self.lxc("query", f"/1.0/instances/{self.name}/state").stdout
        )
        namespace_pid = (
            Path(os.environ["XDG_RUNTIME_DIR"]) / "copilot-lxd/namespace.pid"
        ).read_text()
        profile = (
            Path(f"/proc/{namespace_pid}/root/proc/{state['pid']}/attr/current")
            .read_text()
            .strip()
        )
        self.assertEqual(
            profile,
            "debian-user-config-copilot-lxd//&:copilot-lxd:unconfined (enforce)",
        )

    def test_child_policy_cannot_replace_outer_profile(self):
        name = self.lxc(
            "exec", self.name, "--", "cat", "/sys/kernel/security/apparmor/.ns_name"
        ).stdout.strip()
        self.assertEqual(name, "copilot-lxd")
        policy = "profile debian-user-config-copilot-lxd { }\n"
        self.lxc(
            "exec",
            self.name,
            "--",
            "apparmor_parser",
            "-r",
            "-K",
            input=policy,
        )
        try:
            profile = subprocess.run(
                [
                    "aa-exec",
                    "-p",
                    "debian-user-config-copilot-lxd",
                    "--",
                    "cat",
                    "/proc/self/attr/current",
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            ).stdout.strip()
            self.assertEqual(profile, "debian-user-config-copilot-lxd (enforce)")
        finally:
            self.lxc(
                "exec",
                self.name,
                "--",
                "apparmor_parser",
                "-R",
                "-K",
                input=policy,
            )

    def test_project_mount_is_writable_without_host_root(self):
        with tempfile.TemporaryDirectory(dir=Path.home() / "projects") as directory:
            self.lxc(
                "config",
                "device",
                "add",
                self.name,
                "project",
                "disk",
                f"source={directory}",
                "path=/mnt/project",
            )
            try:
                self.lxc("exec", self.name, "--", "touch", "/mnt/project/created")
                self.assertEqual(
                    (Path(directory) / "created").stat().st_uid, os.getuid()
                )
            finally:
                self.lxc("config", "device", "remove", self.name, "project")

    def test_private_home_and_host_socket_are_not_mountable(self):
        for source in (
            str(Path.home() / ".copilot"),
            "/var/snap/lxd/common/lxd/unix.socket",
        ):
            with self.subTest(source=source):
                result = self.lxc(
                    "config",
                    "device",
                    "add",
                    self.name,
                    "forbidden",
                    "disk",
                    f"source={source}",
                    "path=/mnt/forbidden",
                    check=False,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertRegex(result.stderr, "Missing source path|does not exist")


if __name__ == "__main__":
    unittest.main()
