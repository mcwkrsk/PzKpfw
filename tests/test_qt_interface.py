"""The Qt interface (PySide6), offscreen. Skipped when PySide6 is not installed."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:          # the classic interface still works without Qt
    HAVE_QT = False

SAMPLE = Path(__file__).parent / "data" / "is2_sheets_variant2.is2"


@unittest.skipUnless(HAVE_QT, "PySide6 is not installed")
class QtInterfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name, "APPDATA": self.tmp.name,
                                                "XDG_DATA_HOME": self.tmp.name, "LOCALAPPDATA": self.tmp.name,
                                                "PZKPFW_SECRETS": "file"})
        self.env.start()
        # A modal dialog nobody answers would hang the test run: fail instead.
        from PySide6.QtWidgets import QMessageBox
        self.dialogs = [mock.patch.object(QMessageBox, name, side_effect=AssertionError(f"unexpected dialog: {name}"))
                        for name in ("question", "warning", "critical", "information")]
        for patcher in self.dialogs:
            patcher.start()
        from is2_re.qtui.main_window import MainWindow
        self.window = MainWindow()
        self.window.resize(1400, 860)
        self.window.show()
        self.pump()

    def tearDown(self):
        self.window.session._saved = None
        self.window.session.doc = None
        self.window.close()
        self.window.deleteLater()
        self.pump()
        for patcher in self.dialogs:
            patcher.stop()
        self.env.stop()
        self.tmp.cleanup()

    def pump(self, n=8):
        for _ in range(n):
            self.app.processEvents()
            time.sleep(0.005)

    def open(self):
        self.window.open_file(str(SAMPLE))
        self.pump()
        return self.window.session

    def test_open_shows_blocks_and_sheets(self):
        session = self.open()
        spd = self.window.pages["spd"]
        self.assertGreater(len(spd.view.diagram.nodes), 3)
        self.assertEqual([spd.sheets.tabText(i) for i in range(spd.sheets.count())][:3], ["Общая схема", "z11", "z32"])
        decomposition = self.window.pages["decomposition"]
        # Hidden pages are rebuilt only when shown (keeps edits fast on big projects).
        self.assertIsNotNone(getattr(decomposition, "_stale_event", None))
        self.window.show_page("decomposition")
        self.pump()
        self.assertIsNone(decomposition._stale_event)
        self.assertEqual(decomposition.tabs.count(), 14)          # «Полная диаграмма» + 13 sheets
        self.assertFalse(session.dirty)

    def test_select_block_from_another_sheet_opens_that_sheet(self):
        session = self.open()
        spd = self.window.pages["spd"]
        from is2_re.specifications import action_code
        ident = next(n.get("id") for n in session.doc.actions if action_code(n) == "z41")
        spd.select(ident)
        self.assertIn(ident, spd.view.diagram.nodes)
        self.assertEqual(spd.sheets.tabText(spd.sheets.currentIndex()), "z32")
        self.assertEqual(spd.inspector.ident, ident)

    def test_inspector_edit_and_undo(self):
        session = self.open()
        spd = self.window.pages["spd"]
        ident = session.doc.actions[3].get("id")
        spd.select(ident)
        old = session.doc.action(ident).get("name")
        spd.inspector.name.setPlainText("Новое имя, x")
        spd.inspector.apply()
        self.pump()
        self.assertEqual(session.doc.action(ident).get("name"), "Новое имя, x")
        self.assertTrue(session.dirty)
        self.window.undo()
        self.pump()
        self.assertEqual(session.doc.action(ident).get("name"), old)

    def test_move_and_delete_commands(self):
        session = self.open()
        spd = self.window.pages["spd"]
        parent = next(n.get("id") for n in session.doc.actions if len(session.doc.composition_children(n.get("id"))) >= 3)
        first, second = session.doc.sibling_order(parent)[:2]
        spd.select(first)
        spd.move(1)
        self.pump()
        self.assertEqual(session.doc.sibling_order(parent)[:2], [second, first])
        from PySide6.QtWidgets import QMessageBox
        with mock.patch("is2_re.qtui.spd_page.QMessageBox.question", return_value=QMessageBox.Yes), \
                mock.patch("is2_re.qtui.spd_page.QMessageBox.warning", side_effect=AssertionError("error dialog")):
            spd.select(first)
            count = len(session.doc.actions)
            spd.delete()          # an element with function/arguments: its matrix links go too
        self.pump()
        self.assertLess(len(session.doc.actions), count)

    def test_zoom_is_smooth_and_anchored(self):
        self.open()
        view = self.window.pages["spd"].view
        view.zoom_to(1.0, animate=False)
        view.zoom_by(1.5)
        deadline = time.time() + 2
        from PySide6.QtCore import QAbstractAnimation
        while view._zoom_anim.state() == QAbstractAnimation.Running and time.time() < deadline:
            self.pump(1)
        self.assertAlmostEqual(view.zoom, 1.5, places=2)

    def test_tables_follow_the_project(self):
        session = self.open()
        params = self.window.pages["params"]
        matrix = self.window.pages["matrix"]
        self.window.show_page("params")
        self.window.show_page("matrix")
        self.assertEqual(params.model.rowCount(), len(session.doc.params_node.findall("param")))
        self.assertEqual(matrix.model.rowCount(), len(session.doc.actions))
        self.window.pages["specs"].refresh()
        self.assertGreater(self.window.pages["specs"].model.rowCount(), 0)

    def test_theme_switch_and_menu(self):
        self.open()
        before = self.window.theme
        self.window.toggle_theme()
        self.assertNotEqual(self.window.theme, before)
        self.window.side_menu.open_menu()
        self.pump(30)
        self.assertTrue(self.window.side_menu.isVisible())
        self.window.side_menu.close_menu()
        self.pump(40)
        self.assertFalse(self.window.side_menu.is_open)


if __name__ == "__main__":
    unittest.main()
