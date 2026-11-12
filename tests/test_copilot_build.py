"""Build-tool mounts in the Copilot sandbox."""

import os
import re
import shlex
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


if __name__ == "__main__":
    unittest.main()
