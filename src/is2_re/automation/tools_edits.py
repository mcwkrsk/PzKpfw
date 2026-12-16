"""Edit tools: actions (СПД), matrix links, parameters and objects.

Every edit is one ``session.change`` step (labelled «MCP: …» while a tool runs),
so one Ctrl+Z undoes exactly one MCP call. Dangerous deletions need confirm=true
from the AI and may ask the human («Confirm dangerous actions» setting).
"""
from __future__ import annotations

from ..coursework import set_spd_sheet_heads
from ..specifications import action_code, set_primary_link_power
from . import vocab
from .controller import AutomationError
from .vocab import VocabError


def register(c):
    # ---- actions ------------------------------------------------------------------------------------
    @c.tool("add_action", "Add an action (действие) to the IS-2 structure: under a parent (by id or code) "
                "or at the project root. kind: elementary/sequence/alternative/iteration "
                "(элемент/последовательность/альтернатива/цикл, 0/1/2/3). Adding under an elementary "
                "parent turns the parent into a sequence (as the «+ Дочернее» button does). "
                "Returns the new action id and code.",
            schema={"type": "object", "properties": {
                "name": {"type": "string", "description": "Action name (Название)."},
                "parent": {"type": "string", "description": "Parent action id or code; empty = project root."},
                "kind": {"type": "string", "description": "Construction kind (default: elementary)."},
                "formalization": {"type": "string", "description": "Formalization grade (0..3; default 0)."}},
                "required": ["name"]})
    def add_action(params):
        doc = c.doc()
        spd = c.spd()
        name = str(params.get("name") or "").strip()
        if not name:
            raise AutomationError("BAD_REQUEST", "name is required")
        kind = vocab.resolve_kind(params.get("kind"), "0")
        formal = vocab.resolve_formal(params.get("formalization"), "0")
        parent_ref = str(params.get("parent") or "").strip()
        parent = None
        if parent_ref:
            parent = c.resolve_action(parent_ref)
            if doc.action(parent).get("type") == "0":
                ident = spd.add_child_into_element(parent, name)
                return {"id": ident, "code": action_code(doc.action(ident)), "name": name,
                        "parent": parent, "parent_converted": True}
        ident = spd.create_action(parent, name, kind=vocab.TYPE_EN.get(kind, kind), formal=formal)
        return {"id": ident, "code": action_code(doc.action(ident)), "name": name, "parent": parent}

    @c.tool("insert_action", "Insert a sibling action (соседнее действие) before or after an anchor "
                "(вставить до/после).", schema={"type": "object", "properties": {
                "anchor": {"type": "string", "description": "Anchor action id or code."},
                "name": {"type": "string", "description": "New action name."},
                "position": {"type": "string", "enum": ["before", "after"], "description": "Default: after."}},
                "required": ["anchor", "name"]})
    def insert_action(params):
        c.doc()
        anchor = c.resolve_action(params.get("anchor"))
        name = str(params.get("name") or "").strip()
        if not name:
            raise AutomationError("BAD_REQUEST", "name is required")
        position = str(params.get("position") or "after").lower()
        if position not in ("before", "after"):
            raise AutomationError("BAD_REQUEST", "position must be before or after")
        spd = c.spd()
        ident = spd.insert_sibling_action(anchor, name, after=(position == "after"))
        return {"id": ident, "code": action_code(c.doc().action(ident)), "anchor": anchor, "position": position}

    @c.tool("rename_action", "Rename an action (переименовать действие) by id or code.",
            schema={"type": "object", "properties": {
                "action": {"type": "string", "description": "Action id or code (z11)."},
                "name": {"type": "string", "description": "New name."}},
                "required": ["action", "name"]})
    def rename_action(params):
        doc = c.doc()
        ident = c.resolve_action(params.get("action"))
        name = str(params.get("name") or "").strip()
        if not name:
            raise AutomationError("BAD_REQUEST", "name is required")
        c.spd().rename_action(ident, name)
        return {"id": ident, "code": action_code(doc.action(ident)), "name": name}

    @c.tool("set_action_properties", "Set inspector fields of an action (свойства действия): name, "
                "formalization (0..3), status (0/1), mark (примечание). Only the given fields change; "
                "one undo step.", schema={"type": "object", "properties": {
                "action": {"type": "string", "description": "Action id or code."},
                "name": {"type": "string"},
                "formalization": {"type": "string", "description": "0..3 or a synonym."},
                "status": {"type": "string", "description": "0 (элемент) or 1 (составное)."},
                "mark": {"type": "string", "description": "Remark/marker text."}},
                "required": ["action"]})
    def set_action_properties(params):
        doc = c.doc()
        ident = c.resolve_action(params.get("action"))
        formal = vocab.resolve_formal(params.get("formalization"))
        if params.get("status") is not None and str(params["status"]) not in ("0", "1"):
            raise VocabError(f"status must be 0 or 1, got {params['status']!r}")
        c.spd().set_action_properties(ident, name=params.get("name"), formalization=formal,
                                      status=params.get("status"), mark=params.get("mark"))
        node = doc.action(ident)
        return {"id": ident, "code": action_code(node), "name": node.get("name", ""),
                "formalization": node.get("formalization", "0"), "status": node.get("status", "0"),
                "mark": node.get("mark", "")}

    @c.tool("convert_action", "Change the construction kind (изменить конструкцию) of an action: "
                "elementary/sequence/alternative/iteration (элемент/последовательность/альтернатива/цикл).",
            schema={"type": "object", "properties": {
                "action": {"type": "string", "description": "Action id or code."},
                "kind": {"type": "string", "description": "Target kind."}},
                "required": ["action", "kind"]})
    def convert_action(params):
        doc = c.doc()
        ident = c.resolve_action(params.get("action"))
        kind = vocab.resolve_kind(params.get("kind"))
        if kind is None:
            raise AutomationError("BAD_REQUEST", "kind is required")
        c.spd().convert_selected_action(ident, vocab.TYPE_EN.get(kind, kind))
        node = doc.action(ident)
        return {"id": ident, "code": action_code(node), "kind": node.get("type", ""),
                "kind_name": vocab.TYPE_NAME.get(node.get("type", ""), "")}

    @c.tool("set_alternative_labels", "Set the two branch labels (условия ветвей) of an alternative "
                "(альтернатива).", schema={"type": "object", "properties": {
                "action": {"type": "string", "description": "Alternative action id or code."},
                "labels": {"type": "array", "items": {"type": "string"},
                           "description": "Two labels [условие 1, условие 2]."}},
                "required": ["action", "labels"]})
    def set_alternative_labels(params):
        doc = c.doc()
        ident = c.resolve_action(params.get("action"))
        if doc.action(ident).get("type") != "1":
            raise AutomationError("PRECONDITION_FAILED",
                                  f"action {ident} is not an alternative (альтернатива)")
        labels = params.get("labels") or []
        if not isinstance(labels, list):
            raise AutomationError("BAD_REQUEST", "labels must be a list of two strings")
        c.spd().set_alternative_labels_action(ident, labels[:2])
        return {"id": ident, "labels": [x.get("text", "") for x in doc.action(ident).findall("alts")]}

    @c.tool("move_action", "Move an action up or down among its siblings (переместить действие). "
                "direction: up/-1 or down/+1.", schema={"type": "object", "properties": {
                "action": {"type": "string", "description": "Action id or code."},
                "direction": {"type": "string", "enum": ["up", "down", "-1", "1"], "description": "Default: down."}},
                "required": ["action"]})
    def move_action(params):
        doc = c.doc()
        ident = c.resolve_action(params.get("action"))
        direction = str(params.get("direction") or "down").lower()
        step = {"up": -1, "down": 1, "-1": -1, "1": 1}.get(direction)
        if step is None:
            raise AutomationError("BAD_REQUEST", "direction must be up, down, -1 or 1")
        c.spd().move_action(ident, step)
        parent = c._parent_of(doc, ident)
        return {"id": ident, "parent": parent, "order": doc.sibling_order(parent) if parent else None}

    @c.tool("delete_action", "Delete an action with its subtree, its matrix cells and its conceptual-model "
                "links (удалить действие). Dangerous: needs confirm=true; the preview says what goes away "
                "and the human may be asked (up to 120 s).", destructive=True,
            schema={"type": "object", "properties": {
                "action": {"type": "string", "description": "Action id or code."},
                "confirm": {"type": "boolean", "description": "Required true."}},
                "required": ["action"]})
    def delete_action(params):
        doc = c.doc()
        ident = c.resolve_action(params.get("action"))
        spd = c.spd()
        preview = spd.delete_preview(ident)
        if preview["subtree_count"] > 1 or preview["matrix_links"] or preview["content_links"]:
            if not c.confirm(tr("Удаление действия"),
                             tr("Удалить {code} вместе с вложенными действиями и связями ({count})?").format(
                                 code=preview["code"], count=preview["subtree_count"] - 1)):
                raise AutomationError("USER_DECLINED_OR_TIMEOUT", "deleting the action was declined")
        spd.delete_action(ident)
        return {"deleted": ident, "code": preview["code"], "removed": preview}

    @c.tool("renumber_codes", "Renumber all action codes z11, z21, z3.10 by tree depth and traversal order "
                "(перенумеровать коды). Changes every code; needs confirm=true and the human may confirm.",
            destructive=True,
            schema={"type": "object", "properties": {"confirm": {"type": "boolean"}}})
    def renumber_codes(params):
        c.doc()
        if not c.confirm(tr("Нумерация действий"),
                         tr("Назначить коды вида z11, z21, z3.10 по глубине дерева и порядку обхода?")):
            raise AutomationError("USER_DECLINED_OR_TIMEOUT", "renumbering was declined")
        c.spd().renumber_codes()
        return {"renumbered": True}

    @c.tool("set_sheet_heads", "Choose which composite actions keep their own IS-2 sheet (заголовки "
                "листов): a list of action ids/codes. The rest are drawn on the sheets of their parents.",
            schema={"type": "object", "properties": {
                "actions": {"type": "array", "items": {"type": "string"},
                            "description": "Action ids/codes that become sheet heads."}},
                "required": ["actions"]})
    def set_sheet_heads(params):
        doc = c.doc()
        refs = params.get("actions") or []
        if not isinstance(refs, list):
            raise AutomationError("BAD_REQUEST", "actions must be a list")
        idents = []
        for ref in refs:
            ident = vocab.action_id(doc, ref)
            if ident is None:
                raise AutomationError("NOT_FOUND", f"action {ref!r} not found")
            idents.append(ident)
        c.session().change(c.edit_label(tr("Заголовки SPD-листов изменены (PzKpfw)")),
                           lambda d: set_spd_sheet_heads(d, idents))
        from ..coursework import spd_sheet_heads
        return {"sheet_heads": [action_code(doc.action(i)) for i in spd_sheet_heads(doc)]}

    # ---- matrix links -------------------------------------------------------------------------------
    @c.tool("link_parameter", "Link a parameter to an action in the primary matrix (привязать параметр): "
                "marker * (функция/function), + (аргумент/argument), ? (аргумент альтернативы). "
                "* and + only on elementary actions.", schema={"type": "object", "properties": {
                "action": {"type": "string", "description": "Action id or code."},
                "param": {"type": "string", "description": "Parameter id or sign (D1)."},
                "marker": {"type": "string", "description": "* / + / ? (или функция/аргумент)."}},
                "required": ["action", "param", "marker"]})
    def link_parameter(params):
        doc = c.doc()
        ident = c.resolve_action(params.get("action"))
        pid = c.resolve_param(params.get("param"))
        marker = vocab.resolve_role(params.get("marker"))
        node = doc.action(ident)
        if marker in ("*", "+") and node.get("type") != "0":
            raise AutomationError("PRECONDITION_FAILED",
                                  "functions and arguments are only set on elementary actions (элемент)")
        c.spd().link_parameter(ident, pid, marker)
        return {"action": ident, "param": pid, "marker": marker}

    @c.tool("unlink_parameter", "Remove a parameter link from the matrix (убрать привязку параметра).",
            schema={"type": "object", "properties": {
                "action": {"type": "string", "description": "Action id or code."},
                "param": {"type": "string", "description": "Parameter id or sign (D1)."},
                "marker": {"type": "string", "description": "* / + / ?"}},
                "required": ["action", "param", "marker"]})
    def unlink_parameter(params):
        c.doc()
        ident = c.resolve_action(params.get("action"))
        pid = c.resolve_param(params.get("param"))
        marker = vocab.resolve_role(params.get("marker"))
        c.spd().unlink_parameter(ident, pid, marker)
        return {"action": ident, "param": pid, "marker": marker}

    @c.tool("set_matrix_link_power", "Set the power (степень) of a matrix link, e.g. for аргументы "
                "альтернативы.", schema={"type": "object", "properties": {
                "action": {"type": "string"}, "param": {"type": "string"},
                "marker": {"type": "string"}, "power": {"type": "integer"}},
                "required": ["action", "param", "marker", "power"]})
    def set_matrix_link_power(params):
        doc = c.doc()
        ident = c.resolve_action(params.get("action"))
        pid = c.resolve_param(params.get("param"))
        marker = vocab.resolve_role(params.get("marker"))
        try:
            power = int(params.get("power"))
        except (TypeError, ValueError):
            raise AutomationError("BAD_REQUEST", "power must be an integer")
        def edit(d):
            return set_primary_link_power(d, ident, pid, marker, power)
        value = c.session().change(c.edit_label(tr("Изменена степень связи в матрице")), edit)
        return {"action": ident, "param": pid, "marker": marker, "power": value}

    @c.tool("set_matrix_cell", "Set the marker of a matrix cell (ячейка матрицы): * / + / . or null to "
                "remove the link. Replaces any existing marker on the cell.",
            schema={"type": "object", "properties": {
                "action": {"type": "string"}, "param": {"type": "string"},
                "marker": {"type": "string", "description": "* / + / . or null"}},
                "required": ["action", "param"]})
    def set_matrix_cell(params):
        c.doc()
        ident = c.resolve_action(params.get("action"))
        pid = c.resolve_param(params.get("param"))
        marker = params.get("marker")
        if marker is not None:
            marker = vocab.resolve_role(marker)
            if marker not in ("*", "+", "."):
                raise AutomationError("BAD_REQUEST", "cell marker must be *, + or . (null removes the link)")
        c.page("matrix").set_matrix_cell(ident, pid, marker)
        return {"action": ident, "param": pid, "marker": marker}

    # ---- parameters -----------------------------------------------------------------------------------
    @c.tool("add_parameter", "Add a parameter (параметр): sign (обозначение, e.g. D1), name, group (0..9), "
                "number, object (Узел/Сборочная единица/Деталь by name or id).",
            schema={"type": "object", "properties": {
                "sign": {"type": "string"}, "name": {"type": "string"},
                "group": {"type": "string"}, "number": {"type": "string"},
                "object": {"type": "string", "description": "Object name/id; empty = none."}},
                "required": ["sign"]})
    def add_parameter(params):
        c.doc()
        sign = str(params.get("sign") or "").strip()
        if not sign:
            raise AutomationError("BAD_REQUEST", "sign is required")
        data = {"sign": sign, "name": str(params.get("name") or sign).strip(),
                "group": str(params.get("group") or "5"), "number": str(params.get("number") or "1")}
        obj_ref = str(params.get("object") or "").strip()
        if obj_ref:
            data["o"] = c.resolve_object(obj_ref)
        else:
            data["o"] = ""
        from ..parameter_dialog import next_group_number
        doc = c.doc()
        if params.get("number") is None:
            data["number"] = str(next_group_number(doc.params_node.findall("param"), data["group"]))
        ident = c.page("params").create_parameter(data)
        return {"id": ident, "sign": sign}

    @c.tool("update_parameter", "Change a parameter (изменить параметр) by id or sign: name, sign, group, "
                "number, object. Only the given fields change.", schema={"type": "object", "properties": {
                "param": {"type": "string", "description": "Parameter id or sign."},
                "name": {"type": "string"}, "sign": {"type": "string"},
                "group": {"type": "string"}, "number": {"type": "string"},
                "object": {"type": "string", "description": "Object name/id; \"\" removes the link."}},
                "required": ["param"]})
    def update_parameter(params):
        c.doc()
        ident = c.resolve_param(params.get("param"))
        data = {}
        for key in ("name", "sign", "group", "number"):
            if params.get(key) is not None:
                data[key] = str(params[key])
        if not data:
            raise AutomationError("BAD_REQUEST", "nothing to change")
        if params.get("object") is not None:
            obj_ref = str(params["object"]).strip()
            data["o"] = c.resolve_object(obj_ref) if obj_ref else ""
        else:
            data["o"] = c.doc().parameter(ident).get("o", "")
        c.page("params").update_parameter_action(ident, data)
        return {"id": ident}

    @c.tool("delete_parameter", "Delete a parameter with its matrix cells (удалить параметр). Dangerous: "
                "needs confirm=true; refused while the conceptual model has content links.",
            destructive=True,
            schema={"type": "object", "properties": {
                "param": {"type": "string", "description": "Parameter id or sign."},
                "confirm": {"type": "boolean"}},
                "required": ["param"]})
    def delete_parameter(params):
        c.doc()
        ident = c.resolve_param(params.get("param"))
        if not c.confirm(tr("Удаление параметра"),
                         tr("Удалить параметр {sign} и его связи в матрице?").format(
                             sign=c.doc().parameter(ident).get("sign", ident))):
            raise AutomationError("USER_DECLINED_OR_TIMEOUT", "deleting the parameter was declined")
        c.page("params").delete_parameter_action(ident)
        return {"deleted": ident}

    @c.tool("set_parameter_object", "Assign an object (объект) to a parameter; \"none\" removes the link.",
            schema={"type": "object", "properties": {
                "param": {"type": "string"}, "object": {"type": "string",
                                                         "description": "Object name/id or \"none\"."}},
                "required": ["param", "object"]})
    def set_parameter_object(params):
        doc = c.doc()
        ident = c.resolve_param(params.get("param"))
        obj_ref = str(params.get("object") or "").strip()
        if obj_ref.lower() in ("none", "нет", ""):
            def edit(d):
                d.set_parameter_object(ident, None)
        else:
            obj = c.resolve_object(obj_ref)
            def edit(d):
                d.set_parameter_object(ident, obj)
        c.session().change(c.edit_label(tr("Изменён объект параметра")), edit)
        return {"param": ident, "object": None if obj_ref.lower() in ("none", "нет", "") else obj}

    # ---- objects ------------------------------------------------------------------------------------
    @c.tool("add_object", "Add an object (объект) with a name.", schema={"type": "object", "properties": {
        "name": {"type": "string"}}, "required": ["name"]})
    def add_object(params):
        c.doc()
        name = str(params.get("name") or "").strip()
        if not name:
            raise AutomationError("BAD_REQUEST", "name is required")
        ident = c.page("objects").create_object(name)
        return {"id": ident, "name": name}

    @c.tool("rename_object", "Rename an object (переименовать объект) by id or name.",
            schema={"type": "object", "properties": {
                "object": {"type": "string", "description": "Object id or current name."},
                "name": {"type": "string"}},
                "required": ["object", "name"]})
    def rename_object(params):
        c.doc()
        ident = c.resolve_object(params.get("object"))
        name = str(params.get("name") or "").strip()
        if not name:
            raise AutomationError("BAD_REQUEST", "name is required")
        c.page("objects").rename_object_action(ident, name)
        return {"id": ident, "name": name}

    @c.tool("delete_object", "Delete an object (удалить объект); refused while parameters still use it. "
                "Dangerous: needs confirm=true.", destructive=True,
            schema={"type": "object", "properties": {
                "object": {"type": "string"}, "confirm": {"type": "boolean"}},
                "required": ["object"]})
    def delete_object(params):
        c.doc()
        ident = c.resolve_object(params.get("object"))
        if not c.confirm(tr("Объект"), tr("Удалить объект?")):
            raise AutomationError("USER_DECLINED_OR_TIMEOUT", "deleting the object was declined")
        c.page("objects").delete_object_action(ident)
        return {"deleted": ident}


from ..i18n import tr  # noqa: E402  (used by the confirmations above)