"""Build-tool mounts in the Copilot sandbox."""

import os
import re
import shlex
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path

WRAPPER = Path(__file__).resolve().parents[1] / "scripts/copilot"


class BuildMountTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="copilot build ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = WRAPPER.read_text()

    def arguments(self, variable, end):
        start = self.source.index(f"{variable}=(")
        script = self.source[start : self.source.index(end, start)]
        script = re.sub(
            r"/(?:etc/[a-zA-Z0-9./_-]+|bin|sbin|lib64|lib)(?![a-zA-Z0-9/])",
            lambda match: shlex.quote(str(self.root / match[0].lstrip("/"))),
            script,
        )
        result = subprocess.run(
            [
                "/usr/bin/bash",
                "-euc",
                script
                + f'\nfor argument in "${{{variable}[@]}}"; do printf "%s\\0" "$argument"; done',
            ],
            env=os.environ,
            capture_output=True,
            check=True,
            timeout=10,
        )
        return result.stdout.decode().split("\0")[:-1]

    def test_merged_usr_links_are_not_replaced_with_mount_directories(self):
        for name in ("bin", "sbin", "lib", "lib64"):
            (self.root / name).symlink_to(f"usr/{name}")

        args = self.arguments("SYSTEM_ROOT_BIND_ARGS", "\n# Builds need")

        expected = ["--ro-bind", "/usr", "/usr"]
        for name in ("bin", "sbin", "lib", "lib64"):
            expected += ["--symlink", f"usr/{name}", str(self.root / name)]
        self.assertEqual(args, expected)

    def test_unmerged_directories_are_mounted_and_absent_paths_are_skipped(self):
        for name in ("bin", "sbin", "lib"):
            (self.root / name).mkdir()

        args = self.arguments("SYSTEM_ROOT_BIND_ARGS", "\n# Builds need")

        expected = ["--ro-bind", "/usr", "/usr"]
        for name in ("bin", "sbin", "lib"):
            expected += ["--ro-bind", str(self.root / name), str(self.root / name)]
        self.assertEqual(args, expected)

    def test_build_configuration_excludes_apt_credentials_and_private_sources(self):
        paths = (
            "etc/ld.so.conf",
            "etc/ld.so.conf.d/multiarch.conf",
            "etc/dpkg/origins/ubuntu",
            "etc/apt/trusted.gpg",
            "etc/apt/trusted.gpg.d/ubuntu.gpg",
            "etc/apt/auth.conf",
            "etc/apt/auth.conf.d/private.conf",
            "etc/apt/sources.list",
            "etc/apt/apt.conf.d/private-proxy",
        )
        for path in paths:
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch()

        args = self.arguments("BUILD_CONFIG_BIND_ARGS", "\n# authd tests")

        expected = []
        for path in (
            "etc/ld.so.conf",
            "etc/ld.so.conf.d",
            "etc/dpkg/origins",
            "etc/apt/trusted.gpg",
            "etc/apt/trusted.gpg.d",
        ):
            expected += ["--ro-bind", str(self.root / path), str(self.root / path)]
        self.assertEqual(args, expected)

    def test_optional_build_configuration_is_not_required(self):
        args = self.arguments("BUILD_CONFIG_BIND_ARGS", "\n# authd tests")
        self.assertEqual(args, [])


class VoiceMountTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="copilot voice ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()
        self.source = WRAPPER.read_text()
        self.environment = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.root),
            "COPILOT_HOME": str(self.root / ".copilot"),
            "XDG_RUNTIME_DIR": str(self.runtime),
            "USER_ID": str(os.getuid()),
        }

    def run_section(self, start, end, extra="", **environment):
        start = self.source.index(start)
        end = self.source.index(end, start)
        return subprocess.run(
            ["/usr/bin/bash", "-euc", self.source[start:end] + extra],
            env={**self.environment, **environment},
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def audio_arguments(self, **environment):
        start = self.source.index(
            'if [[ -n "$PULSE_SERVER_IN_SANDBOX"',
            self.source.index("SANDBOX_ENV_ARGS=("),
        )
        end = self.source.index('if [[ -n "$WAYLAND_DISPLAY_IN_SANDBOX"', start)
        result = self.run_section(
            "AUDIO_BIND_ARGS=()", "# Expose the X11 socket",
            "\nSANDBOX_ENV_ARGS=()\n" + self.source[start:end]
            + '\nprintf "%s\\0" "${AUDIO_BIND_ARGS[@]}" -- "${SANDBOX_ENV_ARGS[@]}"',
            **environment,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        args = result.stdout.split("\0")[:-1]
        separator = args.index("--")
        return args[:separator], args[separator + 1:]

    def test_sound_server_and_cookie_are_forwarded_without_host_runtime(self):
        path = self.runtime / "pulse/native"
        path.parent.mkdir()
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(str(path))
        (self.runtime / "bus").touch()
        self.assertEqual(
            self.audio_arguments(),
            (
                ["--ro-bind", str(path), "/tmp/copilot-runtime/pulse/native"],
                ["--setenv", "PULSE_SERVER", "unix:/tmp/copilot-runtime/pulse/native"],
            ),
        )
        config = self.root / "host-config"
        cookie = config / "pulse/cookie"
        cookie.parent.mkdir(parents=True)
        cookie.touch()
        for overrides in (
            {"XDG_CONFIG_HOME": str(config)},
            {"PULSE_SERVER": f"unix:{path}", "PULSE_COOKIE": str(cookie)},
            {"PULSE_SERVER": str(path), "PULSE_COOKIE": str(cookie)},
        ):
            with self.subTest(overrides=overrides):
                mounts, environment = self.audio_arguments(**overrides)
                self.assertEqual(
                    mounts,
                    [
                        "--ro-bind", str(path), "/tmp/copilot-runtime/pulse/native",
                        "--ro-bind", str(cookie), "/tmp/copilot-runtime/pulse-cookie",
                    ],
                )
                self.assertEqual(
                    environment,
                    [
                        "--setenv", "PULSE_SERVER", "unix:/tmp/copilot-runtime/pulse/native",
                        "--setenv", "PULSE_COOKIE", "/tmp/copilot-runtime/pulse-cookie",
                    ],
                )

    def test_missing_sound_server_and_regular_file_do_not_prevent_launch(self):
        self.assertEqual(self.audio_arguments(), ([], []))
        path = self.runtime / "pulse/native"
        path.parent.mkdir()
        path.touch()
        self.assertEqual(self.audio_arguments(), ([], []))

    def test_network_sound_server_and_legacy_cookie_remain_usable(self):
        cookie = self.root / ".pulse-cookie"
        cookie.touch()
        mounts, environment = self.audio_arguments(PULSE_SERVER="tcp:localhost:4713")
        self.assertEqual(
            mounts, ["--ro-bind", str(cookie), "/tmp/copilot-runtime/pulse-cookie"],
        )
        self.assertEqual(environment[2], "tcp:localhost:4713")

    def foundry_storage(self):
        bind = next(
            line.strip().removesuffix(" \\")
            for line in self.source.splitlines()
            if line.startswith('    --bind "$FOUNDRY_DATA_HOME"')
        )
        return self.run_section(
            'FOUNDRY_DATA_HOME="$HOME/.github-copilot-cli"', "\nCACHE_OVERLAY_HOME=",
            "\nset -- " + bind + '\nprintf "%s\\0" "$@"',
        )

    def test_foundry_reuses_host_models_even_with_custom_copilot_home(self):
        storage = self.root / ".github-copilot-cli"
        model = storage / "cache/models/example"
        model.parent.mkdir(parents=True)
        model.write_text("downloaded model")
        self.environment["COPILOT_HOME"] = str(self.root / "custom-copilot")
        for _ in range(2):
            result = self.foundry_storage()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.split("\0")[:-1], [
                "--bind", str(storage), str(storage),
            ])
        self.assertEqual(model.read_text(), "downloaded model")
        self.assertEqual(storage.stat().st_mode & 0o777, 0o700)

    def test_foundry_migrates_private_downloads_without_replacing_host_models(self):
        private = self.root / ".copilot/foundry-data/cache/models"
        private.mkdir(parents=True)
        (private / "private-model").write_text("sandbox download")
        (private / "host-model").write_text("older sandbox download")
        result = self.foundry_storage()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        shared = self.root / ".github-copilot-cli/cache/models"
        self.assertEqual((shared / "private-model").read_text(), "sandbox download")
        (shared / "host-model").write_text("host download")
        result = self.foundry_storage()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual((shared / "host-model").read_text(), "host download")
        self.assertEqual((private / "private-model").read_text(), "sandbox download")

    def test_foundry_storage_rejects_symlink_or_file(self):
        storage = self.root / ".github-copilot-cli"
        storage.symlink_to(self.root, target_is_directory=True)
        result = self.foundry_storage()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("symlinked Foundry storage", result.stderr)
        storage.unlink()
        storage.touch()
        result = self.foundry_storage()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a directory", result.stderr)


if __name__ == "__main__":
    unittest.main()
