"""UI fallback tools: press a visible button, read and answer open dialogs.

These exist so the AI can finish what has no dedicated tool. ``click_button``
refuses destructive button texts (deletion, file replacement, «не сохранять»):
those operations must go through the dedicated confirm-guarded tools instead.
"""
from __future__ import annotations

from .controller import FORBIDDEN_TEXT, AutomationError


def register(c):
    @c.tool("click_button", "Fallback: press a visible button (кнопка) of the application or of the open "
                "dialog by its exact or partial text. Refuses destructive buttons (удалить, перезаписать, "
                "из файла, не сохранять…): use the dedicated tools for those. Dangerous operations never "
                "happen through this tool.", schema={"type": "object", "properties": {
                "text": {"type": "string", "description": "Button text (exact match preferred)."},
                "dialog": {"type": "boolean", "description": "True to look in the open modal dialog only."}},
                "required": ["text"]})
    def click_button(params):
        from PySide6.QtWidgets import QApplication, QPushButton
        text = str(params.get("text") or "").strip()
        if not text:
            raise AutomationError("BAD_REQUEST", "text is required")
        lowered = text.lower()
        if any(bad in lowered for bad in FORBIDDEN_TEXT):
            raise AutomationError("PRECONDITION_FAILED",
                                  f"«{text}» is a destructive action; use the dedicated confirm-guarded "
                                  f"tools (delete_action, save_as, …) instead of clicking")
        modal = QApplication.activeModalWidget()
        scopes = []
        if params.get("dialog"):
            if modal is None:
                raise AutomationError("NOT_FOUND", "no dialog is open")
            scopes = [modal]
        else:
            scopes = [w for w in QApplication.topLevelWidgets() if w.isVisible()]
        target = None
        for widget in scopes:
            for button in widget.findChildren(QPushButton):
                if button.text().strip() == text and button.isEnabled():
                    target = button
                    break
            if target is not None:
                break
        if target is None:
            for widget in scopes:
                for button in widget.findChildren(QPushButton):
                    if lowered in button.text().lower() and button.isEnabled():
                        target = button
                        break
                if target is not None:
                    break
        if target is None:
            raise AutomationError("NOT_FOUND", f"no enabled button with text {text!r}")
        # Re-check the *matched* button: a partial request like "сохранить"
        # must not click "Не сохранять".
        if any(bad in target.text().lower() for bad in FORBIDDEN_TEXT):
            raise AutomationError("PRECONDITION_FAILED",
                                  f"«{target.text()}» is a destructive action; use the dedicated "
                                  f"confirm-guarded tools instead of clicking")
        target.click()
        return {"clicked": target.text()}

    @c.tool("get_dialogs", "Fallback: the open dialogs (диалоги) — title, text and buttons — so the AI "
                "can decide what to press. Allowed even while a modal window is open.",
            read_only=True, idempotent=True, schema={"type": "object", "properties": {}})
    def get_dialogs(params):
        return c.get_dialogs(params)

    @c.tool("answer_dialog", "Fallback: press a button of the open modal dialog (окно подтверждения) by "
                "text, by role (accept/reject) or by index. Allowed while a modal window is open.",
            schema={"type": "object", "properties": {
                "button": {"type": "string", "description": "Button text (exact or partial)."},
                "role": {"type": "string", "enum": ["accept", "reject"],
                         "description": "The dialog's accept/reject button."},
                "index": {"type": "integer", "description": "0-based index among the buttons."}},
                "required": []})
    def answer_dialog(params):
        return c.answer_dialog(params)
