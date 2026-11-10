"""Persist Guake's automatic tab titles without losing recovery snapshots."""

import importlib.machinery
import importlib.util
import json
import tempfile
import types
import unittest
from pathlib import Path


def load_launcher():
    path = Path(__file__).resolve().parents[1] / "guake/guake"
    loader = importlib.machinery.SourceFileLoader("guake_launcher", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


launcher = load_launcher()


class GuakeSessionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.pending = []
        directory = self.directory

        class Guake:
            def __init__(self):
                self.autosave = True
                self.settings = types.SimpleNamespace(
                    general=types.SimpleNamespace(
                        get_boolean=lambda key: self.autosave,
                    ),
                )
                self.labels = ["Terminal"]
                self.fail_save = False
                self.save_tabs()

            def get_xdg_config_directory(self):
                return directory

            def save_tabs(self, filename="session.json"):
                path = directory / filename
                if self.fail_save:
                    path.write_text("partial")
                    raise OSError("disk full")
                path.write_text(json.dumps(self.labels))

        class Notebook:
            def __init__(self, guake):
                self.guake = guake

            def rename_page(self, index, text, user_set=False):
                self.guake.labels[index] = text

        launcher.enable_persistence(Guake, Notebook, self.pending.append)
        self.guake_class = Guake
        self.notebook_class = Notebook
        self.session = directory / "session.json"
        self.previous = directory / "session.previous.json"

    def drain(self):
        while self.pending:
            self.assertFalse(self.pending.pop(0)())

    def test_title_only_changes_save_latest_label_without_another_tab_change(self):
        guake = self.guake_class()
        notebook = self.notebook_class(guake)
        notebook.rename_page(0, "Initial Copilot intent")
        notebook.rename_page(0, "Current Copilot intent")

        self.assertEqual(len(self.pending), 1)
        self.drain()
        self.assertEqual(
            json.loads(self.session.read_text()), ["Current Copilot intent"]
        )
        notebook.rename_page(0, "Next intent", user_set=True)
        self.drain()
        self.assertEqual(json.loads(self.session.read_text()), ["Next intent"])

    def test_disabled_autosave_does_not_schedule_or_run_a_label_save(self):
        guake = self.guake_class()
        notebook = self.notebook_class(guake)
        guake.autosave = False
        notebook.rename_page(0, "Restoring")
        self.assertEqual(self.pending, [])

        guake.autosave = True
        notebook.rename_page(0, "Pending title")
        guake.autosave = False
        self.drain()
        self.assertEqual(json.loads(self.session.read_text()), ["Terminal"])

    def test_startup_preserves_previous_labels_before_shells_replace_them(self):
        self.session.write_text(json.dumps(["Copilot task before reboot"]))
        guake = self.guake_class()
        notebook = self.notebook_class(guake)
        notebook.rename_page(0, "New shell title")
        self.drain()

        self.assertEqual(
            json.loads(self.previous.read_text()),
            ["Copilot task before reboot"],
        )
        self.assertEqual(json.loads(self.session.read_text()), ["New shell title"])

    def test_failed_write_preserves_last_complete_snapshot(self):
        guake = self.guake_class()
        guake.fail_save = True
        with self.assertRaisesRegex(OSError, "disk full"):
            guake.save_tabs()

        self.assertEqual(json.loads(self.session.read_text()), ["Terminal"])
        self.assertEqual(
            sorted(path.name for path in self.directory.iterdir()), ["session.json"]
        )


if __name__ == "__main__":
    unittest.main()
