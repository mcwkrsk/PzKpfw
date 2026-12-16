"""View tools: theme, status bar, tooltips."""
from __future__ import annotations

from .controller import AutomationError


def register(c):
    @c.tool("set_theme", "Set the interface theme (тема оформления): dark or light. Saved for the next "
                "launches; applied now.", idempotent=True,
            schema={"type": "object", "properties": {
                "theme": {"type": "string", "enum": ["dark", "light"]}},
                "required": ["theme"]})
    def set_theme(params):
        from ..ui_theme import save_theme
        theme = str(params.get("theme") or "").lower()
        if theme not in ("dark", "light"):
            raise AutomationError("BAD_REQUEST", "theme must be dark or light")
        c.window.theme = theme
        save_theme(theme)
        c.window.apply_theme()
        return {"theme": theme}

    @c.tool("show_status", "Show a message in the status bar (строка состояния).", idempotent=True,
            schema={"type": "object", "properties": {
                "text": {"type": "string"}},
                "required": ["text"]})
    def show_status(params):
        text = str(params.get("text") or "")
        if not text:
            raise AutomationError("BAD_REQUEST", "text is required")
        c.window.show_status(text)
        return {"shown": text}

    @c.tool("set_tooltips", "Turn interface tooltips (всплывающие подсказки) on/off. Idempotent.",
            idempotent=True,
            schema={"type": "object", "properties": {
                "enabled": {"type": "boolean"}},
                "required": ["enabled"]})
    def set_tooltips(params):
        from ..ui_theme import save_tooltips
        enabled = bool(params.get("enabled", True))
        save_tooltips(enabled)
        return {"tooltips": enabled}
