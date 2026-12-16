"""PzKpfw module «MCP-управление» (1.5.1).

A Qt panel that lets a human allow an AI client (Claude, Cursor, VS Code,
OpenCode …) to drive PzKpfw through the Model Context Protocol, plus the
stdlib-only stdio proxy (``shim.py`` next to this package) the client launches.
Everything stays off until the human presses «Разрешить управление» — and that
choice is remembered (setting ``mcp_enabled``); dangerous operations are
confirmed by the human in the application.
"""
from __future__ import annotations


def register(api):
    """Entry point named in module.json («mcp_module:register»)."""
    if getattr(api, "toolkit", "tk") != "qt":
        # The classic (Tk) interface has no automation layer; this module is Qt-only.
        return
    from .qt_panel import register_qt
    return register_qt(api)
