"""Bundled «WERDEN» module: register() against a fake ModuleAPI (no GUI)."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_MODULE_DIR = str(ROOT / "modules" / "werden")
if _MODULE_DIR not in sys.path:
    sys.path.insert(0, _MODULE_DIR)

from is2_re import __version__  # noqa: E402
from is2_re.document import ProjectDocument  # noqa: E402
from is2_re.modules import parse_manifest  # noqa: E402

import werden as werden_module  # noqa: E402

SAMPLE = ROOT / "tests" / "data" / "is2_sheets_variant2.is2"


def load():
    return ProjectDocument.from_bytes(SAMPLE.read_bytes())


class FakeAPI:
    toolkit = "tk"

    def __init__(self, doc):
        self._doc = doc
        self.commands = {}
        self.shown: list[tuple[str, str]] = []
        self.previews: list[tuple[str, list[str]]] = []

    def document(self):
        return self._doc

    def selected_action(self):
        return self._doc.actions[0].get("id") if self._doc else None

    def add_menu_command(self, label, callback):
        self.commands[label] = callback

    def add_side_panel(self, title, build, *, button=None, tooltip=""):
        # The real hosts call build(frame) themselves; here the panel is not
        # constructed (no display), only the registration is recorded.
        self.panel = (title, build)
        return self

    def show(self):
        pass

    def show_text(self, title, text):
        self.shown.append((title, text))

    def preview_change(self, message, summary, change):
        self.previews.append((message, list(summary)))
        change(self._doc)  # test double applies immediately
        return True


class WerdenModuleTests(unittest.TestCase):
    def test_manifest_is_present_and_compatible(self):
        data = json.loads((ROOT / "modules" / "werden" / "module.json").read_text(encoding="utf-8"))
        manifest = parse_manifest(data)
        self.assertEqual(manifest.id, "werden")
        self.assertEqual(manifest.version, "1.4.1")
        self.assertTrue(manifest.compatible, f"min_app_version must fit app {__version__}")

    def test_register_adds_snapshot_command_without_a_display(self):
        api = FakeAPI(load())
        werden_module.register(api)
        self.assertIn("WERDEN: снимок состояния", api.commands)
        api.commands["WERDEN: снимок состояния"]()
        self.assertEqual(len(api.shown), 1)
        self.assertIn("Действий:", api.shown[0][1])

    def test_panel_run_expressive_and_cognitive_leave_the_document_alone(self):
        doc = load()
        before = doc.to_bytes()
        api = FakeAPI(doc)
        logs: list[str] = []
        werden_module.run_program(api, "ask(nodes)", "Expressive", logs.append)
        self.assertIn("actions:", logs[-1])
        werden_module.run_program(
            api, "hyp(assert(p1:ACTION, manual)); ask(hypotheses)", "Cognitive", logs.append)
        self.assertIn("hyp: p1", logs[-1])
        self.assertEqual(doc.to_bytes(), before)
        self.assertEqual(api.previews, [])

    def test_panel_run_executable_goes_through_preview_change(self):
        doc = load()
        action_id = doc.actions[0].get("id")
        api = FakeAPI(doc)
        logs: list[str] = []
        werden_module.run_program(
            api, f'act(rename_action, {action_id}, "Имя из панели")', "Executable", logs.append)
        self.assertEqual(doc.action(action_id).get("name"), "Имя из панели")
        self.assertEqual(len(api.previews), 1)
        self.assertTrue(any("rename_action" in line for line in api.previews[0][1]))
        self.assertIn("Применено", logs[-1])

    def test_panel_run_reports_werden_refusals_instead_of_raising(self):
        doc = load()
        api = FakeAPI(doc)
        logs: list[str] = []
        werden_module.run_program(api, "act(rename_action, 999999, \"x\")", "Cognitive", logs.append)
        self.assertIn("GRADE_EXCEEDED", logs[-1])
        werden_module.run_program(api, "act(unknown_tool, 1)", "Executable", logs.append)
        self.assertIn("UNKNOWN_TOOL", logs[-1])


if __name__ == "__main__":
    unittest.main()
