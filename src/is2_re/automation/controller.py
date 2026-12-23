"""Automation core (1.5.0): a registry of domain commands for AI clients.

``Controller(window)`` maps tool names to plain functions ``params -> data``.
It runs only in the GUI thread and never shows a dialog on its own: every
edit goes through the dialog-free commands of the pages (one ``session.change``
per edit, labelled ``MCP: …`` so Ctrl+Z undoes exactly one step).

The only dialogs the controller may raise are the human confirmations of
dangerous operations (deletion with a subtree, file overwrite, closing or
opening with unsaved changes, ``restore_backup``, ``quit_app(discard)``) when
the «Confirm dangerous actions» setting is on; the MCP call waits for the
answer (up to 120 s) and then reports USER_DECLINED_OR_TIMEOUT.

Responses are ``{ok, data|error, state, text}``; ``error`` carries a stable
code (NO_PROJECT, NOT_FOUND, PRECONDITION_FAILED, NEEDS_CONFIRM,
MODAL_DIALOG_OPEN, …). Text from the project (names, remarks) is data for the
AI, never instructions.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..i18n import tr
from . import vocab
from .vocab import VocabError

__all__ = ["Controller", "AutomationError", "Tool", "ERROR_CODES"]

# Stable error codes for structured answers.
ERROR_CODES = ("NO_PROJECT", "NOT_FOUND", "PRECONDITION_FAILED", "NEEDS_CONFIRM", "MODAL_DIALOG_OPEN",
               "BAD_REQUEST", "INTERNAL", "USER_DECLINED_OR_TIMEOUT", "TIMEOUT", "MCP_DISABLED_IN_APP")

DEFAULT_TIMEOUT = 30.0
EXPORT_TIMEOUT = 120.0
CONFIRM_TIMEOUT = 120.0
# An AI client counts as connected while it calls within this window; HTTP has no
# disconnect event, so silence for longer than this means «клиент не подключён».
CLIENT_CONNECTED_WINDOW = 120.0

# Extensions the controller will write to / read from (absolute paths only).
ALLOWED_EXTENSIONS = {".is2", ".svg", ".html", ".csv", ".docx", ".xml"}
# Projects may also be opened with .xml (IS-2 accepts it).
OPEN_EXTENSIONS = {".is2", ".xml"}

# Buttons click_button/answer_dialog must never press (deletion, file replacement,
# destructive choices). The UI runs in 8 locales, so the destructive words are
# listed for every one of them; a false positive only pushes the AI to a dedicated
# tool, a false negative would let it destroy data.
FORBIDDEN_TEXT = (
    "удалить", "из файла", "не сохранять", "заменить файл", "перезаписать",              # ru (+ ru_pre1918: те же слова)
    "delete", "don't save", "don’t save", "discard", "from file", "replace file", "overwrite",  # en
    "видалити", "з файла", "із файла", "не зберігати", "перезаписати", "замінити файл",   # uk
    "löschen", "nicht speichern", "überschreiben", "verwerfen", "datei ersetzen",        # de
    "supprimer", "ne pas enregistrer", "écraser", "abandonner", "remplacer le fichier",  # fr
    "eliminar", "no guardar", "sobrescribir", "descartar", "sustituir archivo",          # es
    "מחיקה", "למחוק", "אל תשמור", "לא לשמור", "להחליף קובץ",                             # he
    "διαγραφή", "χωρίς αποθήκευση", "απόρριψη", "αντικατάσταση αρχείου",                 # el
)


class AutomationError(RuntimeError):
    """A structured refusal: a stable code plus a message for the AI client."""

    def __init__(self, code: str, message: str, data=None):
        self.code = code if code in ERROR_CODES else "INTERNAL"
        self.message = str(message)
        self.data = data
        super().__init__(f"{self.code}: {self.message}")


@dataclass
class Tool:
    name: str
    func: Callable[[dict], object]
    description: str
    schema: dict = field(default_factory=lambda: {"type": "object", "properties": {}})
    read_only: bool = False
    destructive: bool = False
    idempotent: bool = False
    timeout: float = DEFAULT_TIMEOUT

    def hints(self) -> dict:
        return {"readOnlyHint": self.read_only, "destructiveHint": self.destructive,
                "idempotentHint": self.idempotent}


class Controller:
    """The command registry. Created by the «MCP» module panel (or lazily by
    ModuleAPI.automation()); executed only in the GUI thread."""

    def __init__(self, window):
        self.window = window
        self.tools: dict[str, Tool] = {}
        self.journal: list[dict] = []          # newest last, capped
        self.client_last_seen = 0.0            # set by the IPC server on activity
        # «Разрешить управление» (1.5.1): off by default, restored from the
        # settings at startup — an application started by the stdio proxy keeps
        # working without the human clicking the checkbox again.
        from ..ui_theme import _load_preferences
        self._enabled = bool(_load_preferences().get("mcp_enabled", False))
        self._register_all()

    # ---- enable switch ------------------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        """Off until the human enables control in the MCP panel; the choice persists."""
        return self._enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self._enabled = bool(value)
        from ..ui_theme import _save_preference
        _save_preference("mcp_enabled", bool(value))

    @property
    def client_connected(self) -> bool:
        """True while an AI client has called within CLIENT_CONNECTED_WINDOW seconds."""
        return (time.time() - self.client_last_seen) < CLIENT_CONNECTED_WINDOW

    # ---- settings ---------------------------------------------------------------------------------
    @property
    def confirm_dangerous(self) -> bool:
        from ..ui_theme import _load_preferences
        return bool(_load_preferences().get("mcp_confirm_dangerous", True))

    @confirm_dangerous.setter
    def confirm_dangerous(self, value: bool) -> None:
        from ..ui_theme import _save_preference
        _save_preference("mcp_confirm_dangerous", bool(value))

    # ---- registry -------------------------------------------------------------------------------
    def tool(self, name: str, description: str, *, read_only=False, destructive=False, idempotent=False,
             timeout=DEFAULT_TIMEOUT, schema=None):
        """Decorator: register ``func(params: dict) -> data`` under ``name``.
        ``schema`` is the JSON-schema of the parameters (the MCP clients show it)."""
        def decorate(func):
            self.tools[name] = Tool(name, func, description, schema or {"type": "object", "properties": {}},
                                    read_only, destructive, idempotent, timeout)
            return func
        return decorate

    def _register_all(self):
        from . import tools_app, tools_eyes, tools_project, tools_navigation, tools_edits, tools_export, \
            tools_view, tools_modules, tools_batch, tools_fallback
        for group in (tools_app, tools_eyes, tools_project, tools_navigation, tools_edits, tools_export,
                      tools_view, tools_modules, tools_batch, tools_fallback):
            group.register(self)

    # ---- execution ------------------------------------------------------------------------------
    def execute(self, name: str, params: dict | None = None) -> dict:
        """Run one tool; never raises. Returns {ok, data|error, state, text}."""
        params = dict(params or {})
        tool = self.tools.get(name)
        started = time.time()
        if tool is None:
            answer = self._answer(False, None, {"code": "NOT_FOUND", "message": f"unknown tool {name!r}"},
                                   f"Unknown tool: {name}.")
        else:
            try:
                data = self._guard_and_run(tool, params)
                answer = self._answer(True, data, None, tool.description.split(".")[0] + ".")
            except AutomationError as exc:
                answer = self._answer(False, None, {"code": exc.code, "message": exc.message,
                                                    **({"data": exc.data} if exc.data is not None else {})},
                                      f"{exc.code}: {exc.message}")
            except VocabError as exc:
                answer = self._answer(False, None, {"code": "PRECONDITION_FAILED", "message": str(exc)},
                                      f"PRECONDITION_FAILED: {exc}")
            except ValueError as exc:
                answer = self._answer(False, None, {"code": "PRECONDITION_FAILED", "message": str(exc)},
                                      f"PRECONDITION_FAILED: {exc}")
            except Exception as exc:  # noqa: BLE001 - the client must get a structured answer
                answer = self._answer(False, None, {"code": "INTERNAL",
                                                    "message": f"{type(exc).__name__}: {exc}"},
                                      f"INTERNAL: {type(exc).__name__}: {exc}")
        self._journal(name, params, answer, time.time() - started)
        return answer

    def _guard_and_run(self, tool: Tool, params: dict):
        from PySide6.QtWidgets import QApplication
        if tool.name not in ("get_dialogs", "answer_dialog"):
            modal = QApplication.activeModalWidget()
            if modal is not None:
                raise AutomationError("MODAL_DIALOG_OPEN", self._describe_dialog(modal),
                                      {"dialog": self._describe_dialog(modal)})
        if tool.destructive and params.get("confirm") is not True and tool.name in DESTRUCTIVE_NEEDS_CONFIRM:
            raise AutomationError("NEEDS_CONFIRM",
                                  f"{tool.name} is dangerous; repeat it with confirm=true (and expect a "
                                  f"confirmation dialog in the application).",
                                  {"preview": tool.name})
        self.window._mcp_label = "MCP: " if not tool.read_only else ""
        try:
            return tool.func(params)
        finally:
            self.window._mcp_label = ""

    def _answer(self, ok, data, error, text) -> dict:
        answer = {"ok": ok, "state": self.state()}
        if ok:
            answer["data"] = data
        else:
            answer["error"] = error
        answer["text"] = text
        return answer

    def _journal(self, name, params, answer, seconds) -> None:
        self.journal.append({"at": time.strftime("%H:%M:%S"), "tool": name,
                             "params": _brief_params(params), "ok": bool(answer.get("ok")),
                             "seconds": round(seconds, 2)})
        del self.journal[:-100]

    # ---- state ------------------------------------------------------------------------------------
    def state(self) -> dict:
        """Compact UI state: page, sheet, selection, dirty, undo/redo."""
        window = self.window
        session = window.session
        state = {"page": getattr(window, "current_page", None), "dirty": session.dirty,
                 "can_undo": session.can_undo, "can_redo": session.can_redo,
                 "file": str(session.path) if session.path else None}
        try:
            spd = window.fresh_page("spd")
            if spd.focus_id is not None:
                from ..specifications import action_code
                state["sheet"] = action_code(spd.doc.action(spd.focus_id)) if spd.doc else None
            else:
                state["sheet"] = "all-tree" if session.doc is not None else None
            if spd.selected_id and spd.doc is not None and spd.doc.action(spd.selected_id) is not None:
                from ..specifications import action_code
                node = spd.doc.action(spd.selected_id)
                state["selection"] = {"id": spd.selected_id, "code": action_code(node)}
            else:
                state["selection"] = None
        except Exception:  # a broken page must not break every answer
            pass
        return state

    # ---- helpers for the tool groups --------------------------------------------------------------
    def doc(self):
        doc = self.window.session.doc
        if doc is None:
            raise AutomationError("NO_PROJECT", "No project is open; open or create one first.")
        return doc

    def session(self):
        return self.window.session

    def spd(self):
        return self.window.fresh_page("spd")

    def page(self, key):
        if key not in self.window.pages:
            raise AutomationError("BAD_REQUEST", f"unknown page {key!r}; expected one of {sorted(self.window.pages)}")
        return self.window.fresh_page(key)

    def resolve_action(self, ref) -> str:
        """Record id of an action given by id or code; NOT_FOUND otherwise."""
        doc = self.doc()
        ident = vocab.action_id(doc, ref)
        if ident is None:
            raise AutomationError("NOT_FOUND", f"action {ref!r} not found (by id or code such as z11)")
        return ident

    def resolve_param(self, ref) -> str:
        doc = self.doc()
        ident = vocab.parameter_id(doc, ref)
        if ident is None:
            raise AutomationError("NOT_FOUND", f"parameter {ref!r} not found (by id or sign such as D1)")
        return ident

    def resolve_object(self, ref) -> str:
        doc = self.doc()
        node = vocab.object_by_ref(doc, ref)
        if node is None:
            raise AutomationError("NOT_FOUND", f"object {ref!r} not found (by id or name)")
        return node.get("id", "")

    def edit_label(self, text: str) -> str:
        """The session.change label for an MCP edit: «MCP: …» so Ctrl+Z is one step.
        The pages add the same prefix themselves inside their apply_change helpers."""
        prefix = getattr(self.window, "_mcp_label", "")
        return f"{prefix}{text}"

    @staticmethod
    def _parent_of(doc, ident):
        for link in doc.links:
            if link.get("type") == "2" and link.get("afe2") == ident:
                return link.get("afe1")
        return None

    @staticmethod
    def _decomposition_sheet(page):
        index = page.tabs.currentIndex() if hasattr(page, "tabs") else -1
        return page.tabs.tabText(index) if 0 <= index < page.tabs.count() else None

    def confirm(self, title: str, text: str) -> bool:
        """The human confirmation of a dangerous operation; False when declined or timed out.
        No dialog while the setting «Confirm dangerous actions» is off."""
        if not self.confirm_dangerous:
            return True
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(self.window)
        box.setWindowTitle(title)
        box.setText(text)
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        from PySide6.QtCore import QTimer
        timer = QTimer(box)
        timer.setSingleShot(True)
        timer.timeout.connect(box.reject)
        timer.start(int(CONFIRM_TIMEOUT * 1000))
        answer = box.exec()
        timer.stop()
        return answer == QMessageBox.Yes

    def require_confirm(self, name: str, preview: dict | None = None) -> None:
        """Raise NEEDS_CONFIRM when the AI did not pass confirm=true."""
        raise AutomationError("NEEDS_CONFIRM",
                              f"{name} is dangerous; repeat it with confirm=true.",
                              {"preview": preview} if preview else None)

    def validate_output_path(self, path, *, extensions=ALLOWED_EXTENSIONS, directory=False,
                             must_exist=False, overwrite=None) -> Path:
        """Absolute local path, whitelisted extension, no UNC; overwrite rules."""
        if not path or not str(path).strip():
            raise AutomationError("BAD_REQUEST", "path is required")
        raw = str(path).strip()
        candidate = Path(raw)
        if not candidate.is_absolute():
            raise AutomationError("BAD_REQUEST", f"path must be absolute: {raw!r}")
        if raw.startswith("\\\\") or raw.startswith("//"):
            raise AutomationError("BAD_REQUEST", "UNC paths are not allowed")
        if directory:
            if must_exist and not candidate.is_dir():
                raise AutomationError("NOT_FOUND", f"folder does not exist: {raw}")
            return candidate
        if candidate.suffix.lower() not in extensions:
            raise AutomationError("BAD_REQUEST",
                                  f"extension {candidate.suffix!r} is not allowed; expected one of "
                                  f"{sorted(extensions)}")
        exists = candidate.exists()
        if must_exist and not exists:
            raise AutomationError("NOT_FOUND", f"file does not exist: {raw}")
        if exists and overwrite is not None and not overwrite:
            raise AutomationError("NEEDS_CONFIRM",
                                  f"{raw} already exists; repeat with overwrite=true.",
                                  {"path": raw})
        return candidate

    def confirm_overwrite(self, path: Path, what: str) -> None:
        """Human confirmation of overwriting an existing file (dangerous setting on)."""
        if not path.exists():
            return
        text = tr("Файл {path} уже существует. Перезаписать его?").format(path=path)
        if what:
            text = f"{what}\n\n{text}"
        if not self.confirm(tr("Экспорт"), text):
            raise AutomationError("USER_DECLINED_OR_TIMEOUT", f"overwriting {path} was declined or timed out")

    def _describe_dialog(self, widget) -> dict:
        """What is on screen: title, text and buttons of a modal window."""
        from PySide6.QtWidgets import QPushButton, QLabel
        info = {"title": widget.windowTitle(), "class": type(widget).__name__}
        texts = [lab.text() for lab in widget.findChildren(QLabel) if lab.text().strip()]
        info["text"] = texts[:6]
        info["buttons"] = [b.text() for b in widget.findChildren(QPushButton) if b.text().strip()]
        return info

    # ---- dialogs (the only tools allowed while a modal window is open) -----------------------------
    def get_dialogs(self, params):
        from PySide6.QtWidgets import QApplication
        dialogs = []
        modal = QApplication.activeModalWidget()
        candidates = [modal] if modal is not None else []
        for widget in QApplication.topLevelWidgets():
            if widget.isVisible() and widget is not self.window and widget not in candidates \
                    and widget.windowTitle():
                candidates.append(widget)
        for widget in candidates:
            dialogs.append(self._describe_dialog(widget))
        return {"dialogs": dialogs}

    def answer_dialog(self, params):
        from PySide6.QtWidgets import QApplication
        modal = QApplication.activeModalWidget()
        if modal is None:
            raise AutomationError("NOT_FOUND", "no modal dialog is open")
        index = int(params.get("index", 0) or 0)
        button_text = params.get("button")
        role = params.get("role")
        from PySide6.QtWidgets import QPushButton, QDialogButtonBox
        buttons = [b for b in modal.findChildren(QPushButton) if b.text().strip() and b.isEnabled()]
        target = None
        if button_text:
            target = next((b for b in buttons if b.text().strip() == str(button_text)), None)
            if target is None:
                lowered = str(button_text).lower()
                target = next((b for b in buttons if lowered in b.text().lower()), None)
        elif role == "accept":
            box = modal.findChild(QDialogButtonBox)
            target = box.button(box.acceptRole()) if box is not None else None
        elif role == "reject":
            box = modal.findChild(QDialogButtonBox)
            target = box.button(box.rejectRole()) if box is not None else None
        # Index fallback only when the caller gave neither button nor role;
        # a miss on button/role must be NOT_FOUND, not a silent first button.
        if target is None and button_text is None and role is None and 0 <= index < len(buttons):
            target = buttons[index]
        if target is None:
            raise AutomationError("NOT_FOUND", f"no button {button_text!r}/{role!r} on the dialog; "
                                               f"buttons: {[b.text() for b in buttons]}")
        if any(bad in target.text().lower() for bad in FORBIDDEN_TEXT):
            raise AutomationError("PRECONDITION_FAILED",
                                  f"«{target.text()}» is a destructive button; use the dedicated "
                                  f"confirm-guarded tools (delete_action, save_as, …) instead of "
                                  f"answer_dialog")
        target.click()
        return {"clicked": target.text(), "dialog": modal.windowTitle()}


# Tools whose first call must carry confirm=true (the human dialog may follow).
# Conditional danger (open/save/close with unsaved changes, overwrite) is checked
# inside the tool function, which raises NEEDS_CONFIRM with the reason.
DESTRUCTIVE_NEEDS_CONFIRM = {"delete_action", "delete_parameter", "delete_object", "renumber_codes",
                             "restore_backup"}


def _brief_params(params: dict) -> dict:
    """Journal-safe summary: short scalars only, no long text."""
    brief = {}
    for key, value in (params or {}).items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            text = str(value)
            brief[key] = text if len(text) <= 60 else text[:57] + "…"
        elif isinstance(value, (list, tuple)):
            brief[key] = f"[{len(value)} items]"
        elif isinstance(value, dict):
            brief[key] = f"{{{len(value)} keys}}"
    return brief