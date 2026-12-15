"""The WERDEN panel for the Qt interface (twin of the Tk panel in __init__.py)."""
from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from . import DEMO_PROGRAMS, MODES, run_program, snapshot_lines


class WerdenPanel:
    def __init__(self, api, frame):
        self.api = api
        self.handle = None
        layout = frame.layout() or QVBoxLayout(frame)
        hint = QLabel("Expressive и Cognitive не меняют проект. Executable выполняется "
                      "только через предпросмотр и отменяется Ctrl+Z.")
        hint.setWordWrap(True)
        hint.setProperty("muted", True)
        layout.addWidget(hint)
        top = QHBoxLayout()
        top.addWidget(QLabel("Режим:"))
        self.mode_box = QComboBox()
        self.mode_box.addItems(MODES)
        self.mode_box.currentTextChanged.connect(lambda _t: self._set_demo())
        top.addWidget(self.mode_box)
        run = QPushButton("Выполнить")
        run.setProperty("primary", True)
        run.clicked.connect(self.run)
        top.addWidget(run)
        snap = QPushButton("Снимок Σ")
        snap.clicked.connect(self.snapshot)
        top.addWidget(snap)
        top.addStretch(1)
        layout.addLayout(top)
        self.program = QPlainTextEdit()
        self._set_demo()
        layout.addWidget(self.program)
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        layout.addWidget(self.log_box, 1)
        doc = self.api.document()
        if doc is not None:
            self._log("\n".join(snapshot_lines(doc)))

    def _set_demo(self):
        self.program.setPlainText(DEMO_PROGRAMS[self.mode_box.currentText()])

    def _log(self, text: str):
        self.log_box.setPlainText(text)

    def snapshot(self):
        doc = self.api.document()
        self._log("\n".join(snapshot_lines(doc)) if doc is not None else "Сначала откройте проект .is2.")

    def run(self):
        text = self.program.toPlainText().strip()
        if self.mode_box.currentText() == "Executable":
            selected = self.api.selected_action()
            if selected and "<id>" in text:
                text = text.replace("<id>", str(selected))
        run_program(self.api, text, self.mode_box.currentText(), self._log)


def register_qt(api):
    holder = {}

    def build(frame):
        holder["panel"] = WerdenPanel(api, frame)

    handle = api.add_side_panel("WERDEN", build, button="WERDEN",
                                tooltip="WERDEN: интерпретатор поверх открытого проекта .is2")
    panel = holder.get("panel")
    if panel is None:
        return
    panel.handle = handle

    def show_panel():
        handle.show()

    api.add_menu_command("WERDEN: панель интерпретатора", show_panel)
