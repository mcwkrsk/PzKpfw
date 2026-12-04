"""PzKpfw interface on Qt (PySide6), the main interface since 1.2.0.

The classic Tk interface (is2_re.gui) remains available: «Меню → Вид →
Классический интерфейс» or ``python -m is2_re.app --classic``.
"""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QIcon
    from PySide6.QtWidgets import QApplication
    # Crisp on 125 % / 150 % screens: Qt is DPI aware; fractional factors pass through unrounded.
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("PzKpfw")
    app.setOrganizationName("PzKpfw")
    app.setStyle("Fusion")
    from .main_window import MainWindow
    window = MainWindow()
    window.show()
    if argv and not argv[0].startswith("-"):
        window.open_file(argv[0])
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
