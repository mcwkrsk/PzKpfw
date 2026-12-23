"""Application tools: status, focus, quit."""
from __future__ import annotations

import os

from .. import __version__
from ..i18n import tr
from .controller import AutomationError


def register(c):
    @c.tool("app_status", "PzKpfw application status: version, pid, uptime, open project, dirty flag, "
                "MCP server state. Read-only.", read_only=True, idempotent=True,
            schema={"type": "object", "properties": {}})
    def app_status(params):
        window = c.window
        session = window.session
        return {"version": __version__, "pid": os.getpid(),
                "project": str(session.path) if session.path else None,
                "project_title": session.title, "dirty": session.dirty,
                "page": getattr(window, "current_page", None),
                "mcp": {"client_connected": c.client_connected,
                        "confirm_dangerous": c.confirm_dangerous}}

    @c.tool("bring_to_front", "Raise the PzKpfw window and activate it (restore from minimised).",
            idempotent=True, schema={"type": "object", "properties": {}})
    def bring_to_front(params):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        window = c.window
        if window.isMinimized():
            window.showNormal()
        window.raise_()
        window.activateWindow()
        QApplication.instance().setActiveWindow(window)
        return {"activated": True}

    @c.tool("quit_app", "Quit PzKpfw. mode: save (save first; fails when the project cannot be saved) or "
                "discard (close losing unsaved changes; dangerous). Dangerous modes need confirm=true and "
                "the application may ask the human for confirmation (up to 120 s).",
            destructive=True,
            schema={"type": "object", "properties": {
                "mode": {"type": "string", "enum": ["save", "discard"], "description": "Default: save."},
                "confirm": {"type": "boolean", "description": "Required true for mode=discard."}}})
    def quit_app(params):
        mode = str(params.get("mode") or "save").lower()
        if mode not in ("save", "discard"):
            raise ValueError("mode must be save or discard")
        window = c.window
        session = window.session
        if session.dirty:
            if mode == "save":
                try:
                    window.save_project()
                except Exception as exc:
                    raise AutomationError("PRECONDITION_FAILED", f"the project could not be saved: {exc}")
            else:
                if params.get("confirm") is not True:
                    raise AutomationError("NEEDS_CONFIRM",
                                          "quit_app(discard) loses unsaved changes; repeat with confirm=true")
                if not c.confirm(tr("Выход"), tr("Выйти из PzKpfw, не сохраняя изменения?")):
                    raise AutomationError("USER_DECLINED_OR_TIMEOUT", "quitting without saving was declined")
        window._mcp_closing = True
        window.close_window()
        from PySide6.QtWidgets import QApplication
        QApplication.instance().quit()
        return {"quitting": True, "mode": mode}