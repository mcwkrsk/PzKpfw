"""Modules in the Qt interface: the right-hand dock, the host side of
ModuleAPI and the «Модули PzKpfw» dialog."""
from __future__ import annotations

import queue
import threading

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QDialog, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QMessageBox, QProgressBar,
                               QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import modules as pz_modules
from ..i18n import tr
from ..ui_theme import _load_preferences, _save_preference
from .theme import palette
from .widgets import button, label


class PanelHandle:
    def __init__(self, dock, key):
        self._dock, self.key = dock, key

    def show(self):
        self._dock.show_panel(self.key)

    def hide(self):
        if self.visible():
            self._dock.hide_dock()

    def toggle(self):
        self._dock.toggle(self.key)

    def visible(self):
        return self._dock.isVisible() and self._dock.current == self.key

    def on_show(self, callback):
        self._dock.panels[self.key]["on_show"].append(callback)


class ModuleDock(QFrame):
    """Right column with module panels; one visible at a time."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.setObjectName("Dock")
        self.setMinimumWidth(300)
        self.panels: dict[str, dict] = {}
        self.current = None
        self.commands: list[tuple[str, object]] = []
        self.module_document_listeners = []
        self.module_theme_listeners = []
        self.loaded_modules = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 4, 4, 4)
        head = QHBoxLayout()
        self.title = label("", heading=True)
        head.addWidget(self.title)
        head.addStretch(1)
        head.addWidget(button("✕", self.hide_dock, flat=True, tooltip=tr("Скрыть панель")))
        layout.addLayout(head)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.module_toolkit = "qt"
        self._changed_timer = QTimer(self)
        self._changed_timer.setSingleShot(True)
        self._changed_timer.setInterval(250)
        self._changed_timer.timeout.connect(self._fire_document_changed)

    # ---- loading ---------------------------------------------------------------------------------
    def load(self):
        try:
            refreshed = pz_modules.refresh_from_sources()
        except OSError:
            refreshed = []
        try:
            self.loaded_modules = pz_modules.load_modules(self, pz_modules.installed_modules())
        except OSError as exc:
            self.window.show_status(tr("Ошибка модуля") + f": {exc}")
            return
        outdated = [m for m in self.loaded_modules if m.enabled and pz_modules.needs_interface_update(m)]
        failed = [m.manifest.name for m in self.loaded_modules
                  if m.enabled and m.error and m not in outdated]
        if failed:
            self.window.show_status(tr("Ошибка модуля") + ": " + ", ".join(failed))
        if outdated:
            self._update_outdated(outdated)
        elif refreshed:
            self.window.show_status(tr("Модули обновлены: {names}").format(names=", ".join(refreshed)))
        self._restore_panel()

    def _restore_panel(self):
        key = _load_preferences().get("dock_panel")
        if isinstance(key, str) and key in self.panels and self.current != key:
            self.show_panel(key)

    def _update_outdated(self, outdated):
        """Modules installed for the classic interface are updated to versions with a Qt panel."""
        names = ", ".join(m.manifest.name for m in outdated)
        ids = [m.manifest.id for m in outdated]
        self.window.show_status(tr("Обновляю модули для нового интерфейса: {names}…").format(names=names))

        def done(results):
            updated = [ident for ident, error in results.items() if not error]
            if updated:
                fresh = [m for m in pz_modules.installed_modules() if m.manifest.id in updated]
                pz_modules.load_modules(self, fresh)
                by_id = {m.manifest.id: m for m in fresh}
                self.loaded_modules = [by_id.get(m.manifest.id, m) for m in self.loaded_modules]
                self._restore_panel()
            errors = [f"{ident}: {error}" for ident, error in results.items() if error]
            if errors:
                self.window.show_status(tr("Модули не обновлены: {errors}. Откройте «Модули → Управление модулями…».")
                                        .format(errors="; ".join(errors)))
            else:
                self.window.show_status(tr("Модули обновлены: {names}").format(names=names))

        def failed(exc):
            self.window.show_status(tr("Модули не обновлены: {errors}. Откройте «Модули → Управление модулями…».")
                                    .format(errors=f"{type(exc).__name__}: {exc}"))

        self.module_run_background(lambda: pz_modules.update_for_interface(ids, "qt"), done, failed)

    def shutdown(self):
        self._changed_timer.stop()
        server = getattr(self.window, "_mcp_server", None)
        if server is not None:
            try:
                server.stop()
            except Exception:  # noqa: BLE001 - shutdown must not raise
                pass

    # ---- panels ----------------------------------------------------------------------------------
    def module_add_panel(self, module, title, build, button_label, tooltip):
        key = f"{module.manifest.id}:{len(self.panels)}"
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        try:
            build(page)
        except Exception as exc:  # a module must not break the editor
            page_layout.addWidget(label(f"{module.manifest.name}: {type(exc).__name__}: {exc}", muted=True, wrap=True))
        self.stack.addWidget(page)
        toggle = button(button_label, lambda: self.toggle(key), checkable=True, tooltip=tooltip or title)
        self.window.dock_buttons.addWidget(toggle)
        self.panels[key] = {"title": title, "page": page, "button": toggle, "on_show": []}
        return PanelHandle(self, key)

    def toggle(self, key):
        if self.isVisible() and self.current == key:
            self.hide_dock()
        else:
            self.show_panel(key)

    def show_panel(self, key):
        panel = self.panels.get(key)
        if panel is None:
            return
        for other in self.panels.values():
            other["button"].setChecked(other is panel)
        self.current = key
        self.stack.setCurrentWidget(panel["page"])
        self.title.setText(panel["title"])
        if not self.isVisible():
            self.show()
            width = _load_preferences().get("dock_width")
            width = width if isinstance(width, int) and width >= 300 else 420
            total = sum(self.window.split.sizes())
            self.window.split.setSizes([max(400, total - width), width])
        for callback in list(panel["on_show"]):
            try:
                callback()
            except Exception as exc:
                self.window.show_status(tr("Ошибка модуля") + f": {exc}")
        _save_preference("dock_panel", key)

    def hide_dock(self):
        if self.isVisible():
            _save_preference("dock_width", int(self.width()))
        self.hide()
        for panel in self.panels.values():
            panel["button"].setChecked(False)
        _save_preference("dock_panel", None)

    def menu_commands(self):
        return list(self.commands)

    def theme_changed(self):
        for callback in list(self.module_theme_listeners):
            try:
                callback()
            except Exception as exc:
                self.window.show_status(tr("Ошибка модуля") + f": {exc}")

    def document_changed(self):
        if self.module_document_listeners:
            self._changed_timer.start()

    def _fire_document_changed(self):
        for callback in list(self.module_document_listeners):
            try:
                callback()
            except Exception as exc:
                self.window.show_status(tr("Ошибка модуля") + f": {type(exc).__name__}: {exc}")

    # ---- ModuleAPI host ----------------------------------------------------------------------------
    def module_command_added(self, module, text, callback):
        def run():
            try:
                callback()
            except Exception as exc:
                QMessageBox.warning(self.window, tr("Ошибка модуля"), f"{module.manifest.name}: {type(exc).__name__}: {exc}")
        self.commands.append((text, run))

    def module_document(self):
        return self.window.session.doc

    def module_project_path(self):
        return self.window.session.path

    def module_apply_change(self, message, change):
        self.window.session.change(message, change)
        self.window.show_status(message)

    def module_show_text(self, title, text):
        box = QMessageBox(self.window)
        box.setWindowTitle(title)
        box.setText(text)
        box.exec()

    def module_select_action(self, ident):
        if self.window.session.doc is None:
            return
        self.window.show_page("spd")
        self.window.fresh_page("spd").reveal(ident)

    def module_selected_action(self):
        return self.window.fresh_page("spd").selected_id if self.window.session.doc is not None else None

    def module_preview_change(self, message, summary, change):
        doc = self.window.session.doc
        if doc is None:
            QMessageBox.information(self.window, tr("Модули"), tr("Сначала откройте проект."))
            return False
        staged = doc.clone()
        try:
            change(staged)
            problems = staged.validate(deep=False)
        except Exception as exc:
            QMessageBox.warning(self.window, tr("Модули"), tr("Изменение не применяется: {error}").format(
                error=f"{type(exc).__name__}: {exc}"))
            return False
        if not ChangePreview(self.window, message, summary, problems).exec():
            return False
        self.module_apply_change(message, change)
        return True

    def module_run_background(self, work, done=None, failed=None):
        box = queue.Queue(maxsize=1)

        def run():
            try:
                box.put((True, work()))
            except BaseException as exc:
                box.put((False, exc))
        threading.Thread(target=run, daemon=True).start()
        timer = QTimer(self)

        def poll():
            try:
                ok, value = box.get_nowait()
            except queue.Empty:
                return
            timer.stop()
            timer.deleteLater()
            callback = done if ok else failed
            if callback is None:
                if not ok:
                    self.window.show_status(tr("Ошибка модуля") + f": {type(value).__name__}: {value}")
                return
            try:
                callback(value)
            except Exception as exc:
                self.window.show_status(tr("Ошибка модуля") + f": {type(exc).__name__}: {exc}")
        timer.timeout.connect(poll)
        timer.start(40)

    def module_notify(self, text):
        self.window.show_status(text)

    def module_palette(self):
        return dict(palette(self.window.theme))

    def module_automation(self):
        """The app automation server (Controller + McpServer), created once per window.
        Backs ModuleAPI.automation() for the «MCP» module; commands run in this GUI thread."""
        server = getattr(self.window, "_mcp_server", None)
        if server is None:
            from is2_re.automation.ipc import McpServer
            server = McpServer(self.window)
            self.window._mcp_server = server
        return server

    def manage_modules(self):
        ModulesDialog(self.window).exec()


class ChangePreview(QDialog):
    def __init__(self, window, message, summary, problems):
        super().__init__(window)
        self.setWindowTitle(message)
        self.resize(620, 440)
        layout = QVBoxLayout(self)
        layout.addWidget(label(message, heading=True, wrap=True))
        layout.addWidget(label(tr("Будут внесены изменения:"), muted=True))
        from PySide6.QtWidgets import QPlainTextEdit
        box = QPlainTextEdit()
        box.setReadOnly(True)
        text = "\n".join("• " + line for line in summary) or tr("(без описания)")
        if problems:
            text += "\n\n" + tr("Проверка проекта после изменения:") + "\n" + "\n".join("  ! " + p for p in problems[:30])
        box.setPlainText(text)
        layout.addWidget(box, 1)
        row = QHBoxLayout()
        row.addWidget(label(tr("Изменение можно отменить через Ctrl+Z."), muted=True))
        row.addStretch(1)
        row.addWidget(button(tr("Отмена"), self.reject))
        row.addWidget(button(tr("Применить"), self.accept, primary=True))
        layout.addLayout(row)


class ModulesDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle(tr("Модули PzKpfw"))
        self.resize(820, 520)
        self.catalogue = []
        layout = QVBoxLayout(self)
        layout.addWidget(label(tr("Модули выполняют код на вашем компьютере. Устанавливайте только модули из каталога PzKpfw или от авторов, которым доверяете."),
                               muted=True, wrap=True))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([tr("Название"), tr("Версия"), tr("Состояние")])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.itemSelectionChanged.connect(self._update)
        layout.addWidget(self.table, 1)
        self.description = label("", wrap=True)
        layout.addWidget(self.description)
        self.status = label("", muted=True)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.hide()
        layout.addWidget(self.progress)
        row = QHBoxLayout()
        self.install_button = button(tr("Установить"), self._install, primary=True)
        self.remove_button = button(tr("Удалить"), self._remove)
        self.toggle_button = button(tr("Выключить"), self._toggle)
        for widget in (self.install_button, self.remove_button, self.toggle_button):
            row.addWidget(widget)
        row.addStretch(1)
        row.addWidget(button(tr("Установить из файла…"), self._install_file))
        row.addWidget(button(tr("Обновить список"), self._load_catalogue))
        row.addWidget(button(tr("Закрыть"), self.accept))
        layout.addLayout(row)
        self._busy = False
        self._fill()
        self._load_catalogue()

    def _rows(self):
        installed = {m.manifest.id: m for m in pz_modules.installed_modules()}
        loaded = {m.manifest.id: m for m in self.window.dock.loaded_modules}
        updates = pz_modules.available_updates(list(installed.values()), self.catalogue)
        rows = []
        for ident, module in installed.items():
            runtime = loaded.get(ident, module)
            if pz_modules.needs_interface_update(runtime) and ident in updates:
                state = tr("Обновите до {version} для нового интерфейса").format(version=updates[ident].manifest.version)
            elif pz_modules.needs_interface_update(runtime):
                state = tr("Нужна новая версия для нового интерфейса")
            elif runtime.error or module.error:
                state = tr("Ошибка")
            elif ident in updates:
                state = tr("Доступна версия {version}").format(version=updates[ident].manifest.version)
            else:
                state = tr("Включён") if module.enabled else tr("Выключен")
            rows.append((ident, module.manifest, state, module, updates.get(ident)))
        for entry in self.catalogue:
            if entry.manifest.id not in installed:
                state = "" if entry.manifest.compatible else tr("Нужна версия PzKpfw {version}").format(
                    version=entry.manifest.min_app_version)
                rows.append((entry.manifest.id, entry.manifest, state, None, entry))
        return rows

    def _fill(self):
        self.rows = self._rows()
        self.table.setRowCount(0)
        for _ident, manifest, state, _module, _entry in self.rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            for column, value in enumerate((manifest.name, manifest.version, state)):
                self.table.setItem(r, column, QTableWidgetItem(value))
        if self.rows:
            self.table.selectRow(0)
        self._update()

    def _selected(self):
        r = self.table.currentRow()
        return self.rows[r] if 0 <= r < len(self.rows) else (None, None, None, None, None)

    def _update(self):
        ident, manifest, _state, module, entry = self._selected()
        self.install_button.setText(tr("Обновить") if module is not None else tr("Установить"))
        self.install_button.setEnabled(entry is not None and entry.manifest.compatible and not self._busy)
        self.remove_button.setEnabled(module is not None and not self._busy)
        self.toggle_button.setEnabled(module is not None and not module.error and not self._busy)
        if module is not None:
            self.toggle_button.setText(tr("Выключить") if module.enabled else tr("Включить"))
        self.description.setText((manifest.description + (f"\n{tr('Автор')}: {manifest.author}" if manifest.author else ""))
                                 if manifest is not None else tr("Нет установленных модулей"))

    def _run(self, text, work, done):
        self._busy = True
        self.status.setText(text)
        self.progress.setRange(0, 0)
        self.progress.show()
        self._update()

        def finish(result=None, error=None):
            self._busy = False
            self.progress.hide()
            done(result, error)
            self._update()
        self.window.dock.module_run_background(work, lambda r: finish(r, None), lambda e: finish(None, e))

    def _load_catalogue(self):
        def done(result, error):
            if error is None:
                self.catalogue = result
                self.status.setText("")
            else:
                self.status.setText(tr("Список модулей не загружен: {error}").format(error=error))
            self._fill()
        self._run(tr("Загрузка списка модулей…"), pz_modules.fetch_catalogue, done)

    def _after_change(self, text):
        self.status.setText((text + " " if text else "") + tr("Изменения вступят в силу после перезапуска PzKpfw."))
        self._fill()

    def _installed(self, manifest, error):
        if error is not None:
            QMessageBox.warning(self, tr("Модули PzKpfw"), str(error))
            return
        self._after_change(tr("Модуль «{name}» установлен.").format(name=manifest.name))

    def _install(self):
        _ident, _manifest, _state, _module, entry = self._selected()
        if entry is None:
            return
        self._run(tr("Установка модуля…"), lambda: pz_modules.install_from_catalogue(entry), self._installed)

    def _install_file(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Установить из файла…"), "", tr("Модуль PzKpfw") + " (*.zip)")
        if not path:
            return
        if QMessageBox.question(self, tr("Модули PzKpfw"),
                                tr("Файл не из каталога: его подлинность не проверена. Установить?")) != QMessageBox.Yes:
            return
        self._run(tr("Установка модуля…"), lambda: pz_modules.install_archive(path), self._installed)

    def _remove(self):
        ident, manifest, _state, module, _entry = self._selected()
        if module is None:
            return
        if QMessageBox.question(self, tr("Модули PzKpfw"), tr("Удалить модуль «{name}»?").format(name=manifest.name)) != QMessageBox.Yes:
            return
        try:
            pz_modules.uninstall(ident)
        except (OSError, pz_modules.ModuleError) as exc:
            QMessageBox.warning(self, tr("Модули PzKpfw"), str(exc))
            return
        self._after_change("")

    def _toggle(self):
        ident, _manifest, _state, module, _entry = self._selected()
        if module is None or module.error:
            return
        try:
            pz_modules.set_enabled(ident, not module.enabled)
        except OSError as exc:
            QMessageBox.warning(self, tr("Модули PzKpfw"), str(exc))
            return
        self._after_change("")
