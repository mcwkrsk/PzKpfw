"""The check panel for the Qt interface."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout)

from .rules import check

LEVEL_LABEL = {"error": "Ошибка", "warning": "Внимание", "info": "Совет"}
LEVEL_MARK = {"error": "✖", "warning": "▲", "info": "•"}


class CheckPanel:
    def __init__(self, api, frame):
        self.api = api
        self.handle = None
        self.findings = []
        layout = frame.layout() or QVBoxLayout(frame)
        top = QHBoxLayout()
        run = QPushButton("Проверить")
        run.setProperty("primary", True)
        run.clicked.connect(self.run)
        top.addWidget(run)
        self.auto = QCheckBox("Сразу после правок")
        self.auto.setChecked(True)
        top.addWidget(self.auto)
        top.addStretch(1)
        layout.addLayout(top)
        self.summary = QLabel("Откройте проект .is2.")
        self.summary.setWordWrap(True)
        self.summary.setProperty("muted", True)
        layout.addWidget(self.summary)
        filters = QHBoxLayout()
        self.show = {}
        for level, text in LEVEL_LABEL.items():
            box = QCheckBox(f"{LEVEL_MARK[level]} {text}")
            box.setChecked(True)
            box.toggled.connect(lambda _v: self._fill())
            self.show[level] = box
            filters.addWidget(box)
        filters.addStretch(1)
        layout.addLayout(filters)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Блок", "Замечание"])
        self.tree.setRootIsDecorated(False)
        self.tree.setWordWrap(True)
        self.tree.setUniformRowHeights(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tree.itemDoubleClicked.connect(self._open)
        self.tree.itemActivated.connect(self._open)
        layout.addWidget(self.tree, 1)
        hint = QLabel("Двойной щелчок по замечанию показывает блок на схеме.")
        hint.setProperty("muted", True)
        hint.setWordWrap(True)
        layout.addWidget(hint)

    def visible(self):
        return self.handle is not None and self.handle.visible()

    def changed(self):
        if self.auto.isChecked() and self.visible():
            self.run()

    def run(self):
        doc = self.api.document()
        if doc is None:
            self.findings = []
            self.summary.setText("Откройте проект .is2.")
            self._fill()
            return
        self.findings = check(doc.root)
        counts = {level: sum(1 for f in self.findings if f.level == level) for level in LEVEL_LABEL}
        if not self.findings:
            self.summary.setText("Замечаний нет: проект соответствует правилам.")
        else:
            self.summary.setText(f"Ошибок: {counts['error']}   Внимание: {counts['warning']}   Советов: {counts['info']}"
                                 + ("\nОшибки нужно исправить: ИС-2 может не открыть файл или курсовую не примут."
                                    if counts["error"] else ""))
        self._fill()

    def _fill(self):
        p = self.api.palette()
        dark = p.get("bg", "#ffffff").lower() < "#808080"
        colours = {"error": "#ff6b61" if dark else "#c62828", "warning": "#e3b341" if dark else "#9a6700",
                   "info": p.get("muted", "#888888")}
        self.tree.clear()
        for finding in self.findings:
            if not self.show[finding.level].isChecked():
                continue
            item = QTreeWidgetItem([f"{LEVEL_MARK[finding.level]} {finding.code}", finding.message])
            item.setForeground(0, QColor(colours[finding.level]))
            item.setToolTip(1, finding.message)
            item.setData(0, Qt.UserRole, finding.action_id)
            self.tree.addTopLevelItem(item)

    def _open(self, item, _column=0):
        ident = item.data(0, Qt.UserRole)
        if ident:
            self.api.select_action(ident)


def register_qt(api):
    holder = {}

    def build(frame):
        holder["panel"] = CheckPanel(api, frame)

    handle = api.add_side_panel("Проверка по правилам ИС-2", build, button="✓ Проверка",
                                tooltip="Проверка проекта по правилам ИС-2 и курсовой")
    panel = holder.get("panel")
    if panel is None:
        return
    panel.handle = handle
    handle.on_show(panel.run)
    api.on_document_changed(panel.changed)
    api.on_theme_changed(panel._fill)

    def run_from_menu():
        handle.show()
        panel.run()
    api.add_menu_command("Проверить по правилам ИС-2", run_from_menu)
