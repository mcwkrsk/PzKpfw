"""Navigation tools: pages, selection, sheets, zoom, fullscreen."""
from __future__ import annotations

from ..coursework import SPD_SHEET_DEPTH, spd_sheet_heads
from ..specifications import action_code
from . import vocab
from .controller import AutomationError

PAGE_KEYS = ("spd", "decomposition", "params", "specs", "matrix", "objects")


def register(c):
    @c.tool("show_page", "Show a page (страница): spd (Формирование СПД), decomposition (Декомпозиция), "
                "params (Параметры), specs (Спецификации), matrix (Матричная диаграмма), objects (Объекты).",
            idempotent=True,
            schema={"type": "object", "properties": {
                "page": {"type": "string", "enum": list(PAGE_KEYS), "description": "Page key."}},
                "required": ["page"]})
    def show_page(params):
        key = str(params.get("page") or "").lower()
        if key not in c.window.pages:
            raise AutomationError("BAD_REQUEST", f"unknown page {key!r}; expected one of {list(PAGE_KEYS)}")
        c.window.show_page(key)
        return {"page": key}

    @c.tool("select_action", "Select an action (действие) in «Формирование СПД» and reveal it on its sheet. "
                "Accepts an id ('12') or a code ('z11').", idempotent=True,
            schema={"type": "object", "properties": {
                "action": {"type": "string", "description": "Action id or code."}},
                "required": ["action"]})
    def select_action(params):
        ident = c.resolve_action(params.get("action"))
        c.window.show_page("spd")
        c.spd().reveal(ident)
        return {"id": ident, "selected": True}

    @c.tool("open_block", "Enter the sheet of a composite action (открыть лист составного действия): the "
                "block must be a sheet head. Use get_action_tree / list_sheets to find heads.",
            idempotent=True,
            schema={"type": "object", "properties": {
                "action": {"type": "string", "description": "Sheet-head action id or code."}},
                "required": ["action"]})
    def open_block(params):
        doc = c.doc()
        ident = c.resolve_action(params.get("action"))
        heads = spd_sheet_heads(doc)
        if ident not in heads:
            raise AutomationError("PRECONDITION_FAILED",
                                  f"action {ident} has no sheet of its own; only sheet heads "
                                  f"({[action_code(doc.action(h)) for h in heads]}) open a sheet")
        c.window.show_page("spd")
        c.spd().open_block(ident)
        return {"id": ident, "opened": True}

    @c.tool("go_back", "Go back one level: on the SPD page the current sheet head leads to the sheet it "
                "was opened from (or the whole tree); on the decomposition page the sheet returns to its "
                "parent sheet.", idempotent=True, schema={"type": "object", "properties": {}})
    def go_back(params):
        current = getattr(c.window, "current_page", None)
        if current == "decomposition":
            decomp = c.page("decomposition")
            if decomp.focus is None:
                raise AutomationError("PRECONDITION_FAILED", "already on the full diagram")
            decomp._open(decomp.focus)
            return {"page": "decomposition", "sheet": c._decomposition_sheet(decomp)}
        spd = c.spd()
        if spd.focus_id is None:
            raise AutomationError("PRECONDITION_FAILED", "already on the whole tree")
        spd.open_block(spd.focus_id)
        return {"page": "spd", "sheet": spd.sheets.tabText(spd.sheets.currentIndex())}

    @c.tool("select_sheet", "Select a sheet: on the SPD page a sheet code (z11) or «Всё дерево»/null for "
                "the whole tree; on the decomposition page a sheet title or index.", idempotent=True,
            schema={"type": "object", "properties": {
                "sheet": {"type": "string", "description": "Sheet code, «Всё дерево»/null, or a decomposition "
                                                           "tab title."},
                "index": {"type": "integer", "description": "Decomposition tab index (alternative to sheet)."}}})
    def select_sheet(params):
        current = getattr(c.window, "current_page", None)
        sheet = params.get("sheet")
        index = params.get("index")
        if current == "decomposition":
            decomp = c.page("decomposition")
            if index is not None:
                if not 0 <= int(index) < decomp.tabs.count():
                    raise AutomationError("NOT_FOUND", f"no decomposition tab with index {index}")
                decomp.tabs.setCurrentIndex(int(index))
            else:
                wanted = str(sheet or "").strip().lower()
                if not wanted:
                    raise AutomationError("BAD_REQUEST", "sheet or index is required on the decomposition page")
                found = next((i for i in range(decomp.tabs.count())
                              if decomp.tabs.tabText(i).strip().lower() == wanted), None)
                if found is None:
                    raise AutomationError("NOT_FOUND", f"no decomposition tab {sheet!r}; "
                                                       f"tabs: {[decomp.tabs.tabText(i) for i in range(decomp.tabs.count())]}")
                decomp.tabs.setCurrentIndex(found)
            decomp.draw(fit=True)
            return {"page": "decomposition", "sheet": c._decomposition_sheet(decomp)}
        doc = c.doc()
        spd = c.spd()
        text = str(sheet or "").strip()
        if text.lower() in ("", "всё дерево", "all tree", "null", "none"):
            spd.show_scene(None, None)
            return {"page": "spd", "sheet": "all-tree"}
        ident = vocab.action_id(doc, text)
        if ident is None or ident not in spd_sheet_heads(doc):
            raise AutomationError("NOT_FOUND", f"sheet {text!r} not found; sheets: "
                                               f"{[action_code(doc.action(h)) for h in spd_sheet_heads(doc)]} + Всё дерево")
        spd.show_scene(ident, SPD_SHEET_DEPTH)
        return {"page": "spd", "sheet": text}

    @c.tool("toggle_tree", "Show or hide the action tree (дерево действий) next to the SPD diagram.",
            idempotent=True,
            schema={"type": "object", "properties": {
                "show": {"type": "boolean", "description": "True/False; empty toggles."}}})
    def toggle_tree(params):
        spd = c.spd()
        show = params.get("show")
        show = spd.tree.isVisible() if show is None else bool(show)
        spd.tree_button.setChecked(show)
        spd._toggle_tree()
        return {"tree_visible": spd.tree.isVisible()}

    @c.tool("fit", "Fit the diagram of the current page into the view (вписать).", idempotent=True,
            schema={"type": "object", "properties": {}})
    def fit(params):
        page = c.window.stack.currentWidget()
        view = getattr(page, "view", None)
        if view is None or not hasattr(view, "fit"):
            raise AutomationError("PRECONDITION_FAILED", "the current page has no diagram")
        view.fit()
        return {"fitted": True}

    @c.tool("set_zoom", "Set the diagram zoom (масштаб схемы), e.g. 1.0 = 100%.", idempotent=True,
            schema={"type": "object", "properties": {
                "value": {"type": "number", "description": "Zoom factor (0.1 .. 4)."}},
                "required": ["value"]})
    def set_zoom(params):
        try:
            value = float(params.get("value"))
        except (TypeError, ValueError):
            raise AutomationError("BAD_REQUEST", "value must be a number")
        if not 0.1 <= value <= 4.0:
            raise AutomationError("BAD_REQUEST", "zoom must be between 0.1 and 4")
        page = c.window.stack.currentWidget()
        view = getattr(page, "view", None)
        if view is None or not hasattr(view, "zoom_to"):
            raise AutomationError("PRECONDITION_FAILED", "the current page has no diagram")
        view.zoom_to(value, animate=False)
        return {"zoom": round(view.zoom, 3)}

    @c.tool("set_fullscreen_diagram", "Show the current diagram page fullscreen (полноэкранный режим схемы); "
                "enabled=false leaves fullscreen.", idempotent=True,
            schema={"type": "object", "properties": {
                "enabled": {"type": "boolean", "description": "True/False (default true)."}}})
    def set_fullscreen_diagram(params):
        enabled = bool(params.get("enabled", True))
        window = c.window
        if enabled:
            if getattr(window, "current_page", None) not in ("spd", "decomposition"):
                window.show_page("spd")
            window.showFullScreen()
        else:
            window.showNormal()
        return {"fullscreen": enabled}