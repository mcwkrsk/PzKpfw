"""The «MCP-управление» panel (Qt).

Shows the local MCP server state (port, client, call log), lets the human allow
or instantly block AI control, and copies the client configuration (Claude
Desktop, Cursor, VS Code, OpenCode, «claude mcp add …») that points at
``shim.py``.

The server listens from the moment the module loads so the stdio proxy always
finds the running application, but every call is refused with MCP_DISABLED_IN_APP
until the human turns «Разрешить управление» on. The choice persists (setting
``mcp_enabled``), so an application started by the proxy keeps working without
another click. Dangerous operations are additionally confirmed by the human
inside PzKpfw (setting on by default).
"""
from __future__ import annotations

import json

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QApplication, QCheckBox, QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)

from .config import SHIM_PATH, cli_command, client_config, console_python

try:
    from is2_re.i18n import tr
except ImportError:  # the module only runs inside the application, but stay safe
    def tr(message):
        return message


def _muted(text, wrap=True):
    widget = QLabel(text)
    widget.setProperty("muted", True)
    widget.setWordWrap(wrap)
    return widget


class McpPanel:
    def __init__(self, api, frame):
        self.api = api
        self.frame = frame
        self.server = api.automation()
        try:
            self.server.start()          # listen + discovery file; calls stay gated
        except OSError as exc:
            self.server_error = str(exc)
        else:
            self.server_error = ""
        layout = frame.layout() or QVBoxLayout(frame)
        self._build(layout)
        self.timer = QTimer(frame)
        self.timer.setInterval(700)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    # ---- build ---------------------------------------------------------------------------------------
    def _build(self, layout):
        layout.addWidget(QLabel("Управление через MCP"))
        layout.setProperty("heading", True)
        layout.addWidget(_muted(
            tr("AI-клиент (Claude, Cursor, VS Code, OpenCode) может читать проект и вносить "
               "правки по протоколу MCP. Правки — одна отмена (Ctrl+Z) на вызов; опасные "
               "операции подтверждает человек в окне PzKpfw.")))
        layout.addSpacing(6)

        self.enable_box = QCheckBox("Разрешить управление")
        self.enable_box.setChecked(bool(self.server.enabled))
        self.enable_box.toggled.connect(self._toggled)
        layout.addWidget(self.enable_box)

        self.confirm_box = QCheckBox("Подтверждать опасные операции человеком")
        self.confirm_box.setToolTip("Удаление с поддеревом, перезапись файла, закрытие/открытие с "
                                    "несохранёнными изменениями, восстановление копии — только после "
                                    "подтверждения в окне PzKpfw (ожидание до 120 с).")
        self.confirm_box.setChecked(bool(self.server.controller.confirm_dangerous))
        self.confirm_box.toggled.connect(self._confirm_toggled)
        layout.addWidget(self.confirm_box)
        layout.addSpacing(6)

        self.status_label = _muted("")
        layout.addWidget(self.status_label)

        row = QHBoxLayout()
        self.disable_button = QPushButton("Отключить")
        self.disable_button.setProperty("danger", True)
        self.disable_button.setToolTip("Мгновенно запретить все вызовы AI-клиента.")
        self.disable_button.clicked.connect(self._disable)
        row.addWidget(self.disable_button)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addSpacing(8)

        layout.addWidget(QLabel("<b>Журнал вызовов</b>"))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(200)
        self.log.setPlaceholderText("Вызовов ещё не было.")
        layout.addWidget(self.log, 1)

        layout.addWidget(QLabel("<b>Конфигурация клиента</b>"))
        layout.addWidget(_muted(f"Прокси: {SHIM_PATH}"))
        self.config_warning = _muted("")
        self.config_warning.setVisible(False)
        warning = console_python()[1]
        if warning:
            self.config_warning.setText(warning)
            self.config_warning.setVisible(True)
        buttons = QHBoxLayout()
        # OpenCode first, Claude last and simply «Claude»: the long
        # «Claude Desktop» label does not fit the button width.
        for label, key in (("OpenCode", "opencode"), ("Cursor", "cursor"),
                           ("VS Code", "vscode"), ("Claude", "claude_desktop")):
            button = QPushButton(tr(label))
            button.setToolTip("Скопировать JSON-конфигурацию в буфер обмена")
            button.clicked.connect(lambda _c=False, k=key: self._copy_config(k))
            buttons.addWidget(button)
        layout.addLayout(buttons)
        cli = QPushButton("Скопировать «claude mcp add …»")
        cli.setToolTip("Команда для терминала Claude Code")
        cli.clicked.connect(self._copy_cli)
        layout.addWidget(cli)
        layout.addStretch(1)

    # ---- actions -------------------------------------------------------------------------------------
    def _toggled(self, on):
        self.server.enabled = bool(on)
        self.refresh()

    def _disable(self):
        # Мгновенный запрет: каждый вызов сразу получает MCP_DISABLED_IN_APP.
        # Сервер не останавливаем: файл обнаружения остаётся, и stdio-прокси не
        # запускает второе приложение, пока MCP-сессия клиента ещё жива.
        self.enable_box.setChecked(False)
        self.server.enabled = False
        self.refresh()

    def _confirm_toggled(self, on):
        self.server.controller.confirm_dangerous = bool(on)

    def _copy(self, text, what):
        QApplication.clipboard().setText(text)
        self.api.notify(tr("MCP: {what} скопировано в буфер обмена").format(what=tr(what)))

    def _copy_config(self, key):
        config, _warning = client_config(key)
        self._copy(json.dumps(config, ensure_ascii=False, indent=2),
                   {"claude_desktop": "конфигурация Claude Desktop", "cursor": "конфигурация Cursor",
                    "vscode": "конфигурация VS Code", "opencode": "конфигурация OpenCode"}[key])

    def _copy_cli(self):
        self._copy(cli_command(), "команда claude mcp add")

    # ---- status ----------------------------------------------------------------------------------------
    def refresh(self):
        server = self.server
        controller = server.controller
        if self.server_error:
            self.status_label.setText(f"Сервер не запущен: {self.server_error}")
        elif not server.running:
            self.status_label.setText("Сервер остановлен.")
        else:
            state = "вызовы разрешены" if server.enabled else "вызовы запрещены (включите «Разрешить управление»)"
            client = "клиент подключён" if controller.client_connected else "клиент не подключён"
            self.status_label.setText(f"Сервер: 127.0.0.1:{server.port} · {state} · {client}")
        self.enable_box.setChecked(bool(server.enabled))
        journal = controller.journal[-40:]
        lines = [f"{entry['at']}  {entry['tool']}  {'✓' if entry['ok'] else '✗'}  {entry['seconds']} с"
                 for entry in journal]
        self.log.setPlainText("\n".join(lines))


def register_qt(api):
    holder = {}

    def build(frame):
        holder["panel"] = McpPanel(api, frame)

    handle = api.add_side_panel("MCP-управление", build, button="⌘ MCP",
                                tooltip="Управление PzKpfw через Model Context Protocol (AI-клиент)")
    if holder.get("panel") is None:
        return
    api.add_menu_command("MCP-управление", handle.show)
