"""ProjectSession: open, edit, undo/redo, save (no user interface)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from is2_re.session import ProjectSession, SessionError

SAMPLE = Path(__file__).parent / "data" / "is2_sheets_variant2.is2"


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name, "XDG_DATA_HOME": self.tmp.name})
        self.env.start()
        self.events = []
        self.session = ProjectSession()
        self.session.subscribe(lambda e: self.events.append(e.kind))

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_open_edit_undo_redo_save(self):
        s = self.session
        s.open(SAMPLE)
        self.assertFalse(s.dirty)
        ident = s.doc.actions[2].get("id")
        old = s.doc.action(ident).get("name")
        s.change("rename", lambda doc: doc.update_action(ident, name="Новое имя"))
        self.assertTrue(s.dirty)
        self.assertEqual(s.doc.action(ident).get("name"), "Новое имя")
        self.assertEqual(s.undo(), "rename")
        self.assertEqual(s.doc.action(ident).get("name"), old)
        self.assertFalse(s.dirty)                       # back to the saved state
        s.redo()
        self.assertEqual(s.doc.action(ident).get("name"), "Новое имя")
        target = Path(self.tmp.name) / "out.is2"
        s.save(target)
        self.assertFalse(s.dirty)
        self.assertEqual(s.path, target)
        self.assertEqual(self.events[:4], ["open", "edit", "undo", "redo"])
        self.assertIn("save", self.events)

    def test_failed_edit_leaves_project_untouched(self):
        s = self.session
        s.open(SAMPLE)
        before = s.snapshot

        def broken(doc):
            doc.update_action(doc.actions[0].get("id"), name="half-done")
            raise ValueError("boom")
        with self.assertRaises(ValueError):
            s.change("broken", broken)
        self.assertEqual(s.snapshot, before)
        self.assertNotEqual(s.doc.actions[0].get("name"), "half-done")
        self.assertFalse(s.can_undo)

    def test_invalid_project_is_not_saved(self):
        s = self.session
        s.open(SAMPLE)
        s.change("break", lambda doc: doc.links[0].set("afe2", "9999"), staged=False)
        with self.assertRaises(SessionError):
            s.save(Path(self.tmp.name) / "bad.is2")

    def test_backup_is_made_when_overwriting(self):
        s = self.session
        target = Path(self.tmp.name) / "p.is2"
        target.write_bytes(SAMPLE.read_bytes())
        s.open(target)
        ident = s.doc.actions[2].get("id")
        s.change("rename", lambda doc: doc.update_action(ident, name="x"))
        backup = s.save()
        self.assertIsNotNone(backup)
        self.assertTrue(Path(backup.path).is_file())


if __name__ == "__main__":
    unittest.main()
