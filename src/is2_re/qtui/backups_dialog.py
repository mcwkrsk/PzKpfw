"""«Резервные копии» of the open project."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QHBoxLayout, QHeaderView, QMessageBox, QTableWidget, QTableWidgetItem, QVBoxLayout

from ..backups import backups_home, create_project_backup, list_project_backups, restore_project_backup
from ..i18n import tr
from .widgets import button, label


class BackupsDialog(QDialog):
    def __init__(self, window, path):
        super().__init__(window)
        self.window, self.path = window, path
        self.setWindowTitle(tr("Резервные копии") + f" — {path.name}")
        self.resize(820, 420)
        layout = QVBoxLayout(self)
        layout.addWidget(label(tr("Копии хранятся в общей папке приложения: {path}. Перед восстановлением текущий файл тоже сохраняется в копию.").format(
            path=backups_home()), muted=True, wrap=True))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([tr("Создана (UTC)"), tr("Размер"), tr("Состояние")])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(button(tr("Создать копию сейчас"), self._create))
        self.restore_button = button(tr("Восстановить выбранную"), self._restore, primary=True)
        row.addWidget(self.restore_button)
        row.addStretch(1)
        row.addWidget(button(tr("Закрыть"), self.accept))
        layout.addLayout(row)
        self._fill()

    def _fill(self):
        self.records = list_project_backups(self.path)
        self.table.setRowCount(0)
        for record in self.records:
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setItem(r, 0, QTableWidgetItem(record.created_at))
            self.table.setItem(r, 1, QTableWidgetItem(f"{record.size_bytes / 1024:.1f} KB"))
            self.table.setItem(r, 2, QTableWidgetItem(tr("в порядке") if record.valid_xml else tr("повреждена")))
        if self.records:
            self.table.selectRow(0)
        self.restore_button.setEnabled(bool(self.records))

    def _create(self):
        try:
            create_project_backup(self.path)
        except Exception as exc:
            QMessageBox.warning(self, tr("Резервные копии"), str(exc))
        self._fill()

    def _restore(self):
        row = self.table.currentRow()
        if row < 0:
            return
        record = self.records[row]
        if QMessageBox.question(self, tr("Резервные копии"),
                                tr("Заменить файл проекта выбранной копией? Несохранённые изменения будут потеряны.")) != QMessageBox.Yes:
            return
        try:
            self.restore_backup(record)
            self.accept()
        except Exception as exc:
            QMessageBox.warning(self, tr("Резервные копии"), str(exc))

    def restore_backup(self, record):
        """No dialogs: replace the project file with the backup copy and reopen it."""
        restore_project_backup(record.path, self.path, overwrite=True)
        self.window.session.open(self.path)
        self.window.show_status(tr("Проект восстановлен из резервной копии"))
