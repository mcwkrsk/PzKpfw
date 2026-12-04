#!/usr/bin/env python3
"""Smoke test of the Qt interface: window, every page, edits, undo, save.

Runs with the real platform plugin (Windows) or QT_QPA_PLATFORM=offscreen.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["XDG_CONFIG_HOME"] = os.environ["APPDATA"] = tmp
        os.environ["XDG_DATA_HOME"] = os.environ["LOCALAPPDATA"] = tmp
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from is2_re.qtui.main_window import MainWindow, PAGES
        window = MainWindow()
        window.resize(1400, 860)
        window.show()

        def pump(n=10):
            for _ in range(n):
                app.processEvents()
                time.sleep(0.01)
        pump()
        sample = ROOT / "tests" / "data" / "is2_sheets_variant2.is2"
        window.open_file(str(sample))
        pump()
        session = window.session
        assert session.doc is not None and not session.dirty
        for key, _title in PAGES:
            window.show_page(key)
            pump(3)
        spd = window.pages["spd"]
        window.show_page("spd")
        first = session.doc.actions[3].get("id")
        spd.select(first)
        assert spd.view.diagram.nodes.get(first) is not None
        spd.view.zoom_to(1.5, animate=False)
        name = session.doc.action(first).get("name")
        session.change("smoke", lambda doc: doc.update_action(first, name=name + " (smoke)"))
        pump()
        assert session.dirty and session.can_undo
        window.undo()
        pump()
        assert session.doc.action(first).get("name") == name
        target = Path(tmp) / "copy.is2"
        assert window._save_to(target) and target.exists() and not session.dirty
        for sheet in range(spd.sheets.count()):
            spd.sheets.setCurrentIndex(sheet)
            pump(2)
        window.side_menu.open_menu()
        pump(30)
        window.side_menu.close_menu()
        pump(30)
        window.toggle_theme()
        pump()
        window.close()
        pump()
    print("Qt smoke checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
