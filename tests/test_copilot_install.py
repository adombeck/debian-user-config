"""Installation of version-controlled Copilot instructions and extensions."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


COPILOT = Path(__file__).resolve().parents[1] / "copilot"


class CopilotInstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name) / "home with spaces"
        self.home.mkdir()
        self.config = self.home / ".copilot"

    def install(self):
        return subprocess.run(
            ["bash", str(COPILOT / "install.sh")],
            env={**os.environ, "HOME": str(self.home)},
            capture_output=True,
            text=True,
        )

    def test_fresh_install_links_instructions_and_extensions(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        sources = [COPILOT / "copilot-instructions.md"]
        sources.extend((COPILOT / "instructions").glob("*.md"))
        sources.extend(path for path in (COPILOT / "extensions").iterdir() if path.is_dir())
        for source in sources:
            with self.subTest(source=source):
                target = self.config / source.relative_to(COPILOT)
                self.assertTrue(target.is_symlink())
                self.assertEqual(target.resolve(), source.resolve())

    def test_reinstall_preserves_backups_and_unmanaged_instructions(self):
        instructions = self.config / "instructions"
        instructions.mkdir(parents=True)
        main = self.config / "copilot-instructions.md"
        main.write_text("original main instructions\n")
        managed = instructions / "git-wrap-commit-messages.md"
        managed.write_text("original wrapping instructions\n")
        unmanaged = instructions / "local.md"
        unmanaged.write_text("unmanaged instructions\n")
        extension = self.config / "extensions/session-notify"
        extension.mkdir(parents=True)
        (extension / "local.txt").write_text("original extension\n")

        for _ in range(2):
            result = self.install()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(main.is_symlink())
            self.assertTrue(managed.is_symlink())
            self.assertEqual(
                main.with_name(main.name + ".orig").read_text(),
                "original main instructions\n",
            )
            self.assertEqual(
                managed.with_name(managed.name + ".orig").read_text(),
                "original wrapping instructions\n",
            )
            self.assertEqual(unmanaged.read_text(), "unmanaged instructions\n")
            self.assertEqual(
                (extension.with_name(extension.name + ".orig") / "local.txt").read_text(),
                "original extension\n",
            )

    def test_existing_backup_is_not_overwritten(self):
        self.config.mkdir()
        main = self.config / "copilot-instructions.md"
        main.write_text("current instructions\n")
        backup = self.config / "copilot-instructions.md.orig"
        backup.write_text("previous backup\n")

        result = self.install()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Refusing to overwrite existing backup", result.stderr)
        self.assertFalse(main.is_symlink())
        self.assertEqual(main.read_text(), "current instructions\n")
        self.assertEqual(backup.read_text(), "previous backup\n")


if __name__ == "__main__":
    unittest.main()
