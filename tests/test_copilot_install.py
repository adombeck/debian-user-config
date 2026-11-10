"""Per-file installation of version-controlled Copilot dotfiles."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


DOTFILES = Path(__file__).resolve().parents[1] / "dotfiles"


class CopilotInstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name) / "home with spaces"
        self.home.mkdir()
        self.config = self.home / ".copilot"
        self.dotfiles = Path(temporary.name) / "dotfiles"
        self.dotfiles.mkdir()
        shutil.copy2(DOTFILES / "install.sh", self.dotfiles / "install.sh")
        shutil.copytree(
            DOTFILES / ".copilot",
            self.dotfiles / ".copilot",
            ignore=shutil.ignore_patterns("*.lock"),
        )

    def install(self, answers=""):
        return subprocess.run(
            ["bash", str(self.dotfiles / "install.sh")],
            env={**os.environ, "HOME": str(self.home), "SHELL": "/usr/bin/zsh"},
            input=answers,
            capture_output=True,
            text=True,
        )

    def test_fresh_install_links_individual_files(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.config.is_symlink())
        self.assertFalse((self.config / "instructions").is_symlink())
        sources = (self.dotfiles / ".copilot").rglob("*")
        for source in sources:
            if not source.is_file():
                continue
            with self.subTest(source=source):
                target = self.home / source.relative_to(self.dotfiles)
                self.assertTrue(target.is_symlink())
                self.assertEqual(target.resolve(), source.resolve())

    def test_reinstall_preserves_backups_and_unmanaged_instructions(self):
        instructions = self.config / "instructions"
        instructions.mkdir(parents=True)
        main = self.config / "copilot-instructions.md"
        main.write_text("original main instructions\n")
        managed = instructions / "git-wrap-commit-messages.instructions.md"
        managed.write_text("original wrapping instructions\n")
        unmanaged = instructions / "local.md"
        unmanaged.write_text("unmanaged instructions\n")
        settings = self.config / "settings.json"
        settings.write_text('{"theme": "dark"}\n')
        runtime = self.config / "session-state/example"
        runtime.mkdir(parents=True)
        (runtime / "events.jsonl").write_text("runtime state\n")

        for answers in ("y\ny\ny\n", ""):
            result = self.install(answers)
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
                settings.with_name(settings.name + ".orig").read_text(),
                '{"theme": "dark"}\n',
            )
            self.assertEqual((runtime / "events.jsonl").read_text(), "runtime state\n")
            self.assertFalse(self.config.is_symlink())

    def test_declining_replacement_leaves_existing_file(self):
        self.config.mkdir()
        settings = self.config / "settings.json"
        settings.write_text('{"theme": "dark"}\n')

        result = self.install("n\n")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(settings.is_symlink())
        self.assertEqual(settings.read_text(), '{"theme": "dark"}\n')
        self.assertFalse((self.config / "settings.json.orig").exists())

    def test_settings_runtime_lock_is_not_installed(self):
        lock = self.dotfiles / ".copilot/settings.json.lock"
        lock.touch()

        result = self.install()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(lock.is_file())
        self.assertFalse((self.config / lock.name).exists())


if __name__ == "__main__":
    unittest.main()
