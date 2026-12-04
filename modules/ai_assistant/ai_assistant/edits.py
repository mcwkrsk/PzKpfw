"""Project edits proposed by the model.

The model answers with a ```pzkpfw-edit``` block (JSON: summary + list of
operations, see context.SYSTEM_PROMPT). ``parse_edit_blocks`` finds them,
``EditPlan`` checks them and describes them in Russian, ``EditPlan.apply``
performs them on a ProjectDocument (the host runs it on a copy first and
then as one undoable change).
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from is2_re.coursework import renumber_structure, set_alternative_labels, set_spd_sheet_heads, spd_sheet_heads
from is2_re.decomposition import convert_action
from is2_re.specifications import action_code, add_primary_link, remove_primary_link

BLOCK_RE = re.compile(r"```pzkpfw-edit\s*\n(.*?)```", re.S)

TYPES = {"элемент": "0", "element": "0", "альтернатива": "1", "alternative": "1",
         "последовательность": "2", "sequence": "2"}
TYPE_NAME = {"0": "элемент", "1": "альтернатива", "2": "последовательность", "3": "цикл"}
FORMAL = {"ан.": "0", "ан": "0", "аналитическая": "0", "0": "0",
          "э": "1", "эмпирическая": "1", "1": "1",
          "ал.": "2", "ал": "2", "алгоритмическая": "2", "2": "2",
          "с": "3", "статистическая": "3", "3": "3"}
FORMAL_NAME = {"0": "аналитическая", "1": "эмпирическая", "2": "алгоритмическая", "3": "статистическая"}
ROLES = {"*": "*", "функция": "*", "+": "+", "аргумент": "+", "?": "?", "аргумент альтернативы": "?"}
ROLE_NAME = {"*": "функция", "+": "аргумент", "?": "аргумент альтернативы"}
OBJECTS = {"узел": "2", "узел(виртуальный)": "2", "узел (виртуальный)": "2", "сборочная единица": "3",
           "се": "3", "деталь": "4", "2": "2", "3": "3", "4": "4"}
OBJECT_NAME = {"2": "Узел", "3": "Сборочная единица", "4": "Деталь"}


class EditError(ValueError):
    """Problem with a proposed edit, worded for the user."""


def parse_edit_blocks(text: str) -> list[dict]:
    plans = []
    for raw in BLOCK_RE.findall(text or ""):
        try:
            data = json.loads(raw)
        except ValueError as exc:
            plans.append({"error": f"блок правок не читается как JSON: {exc}"})
            continue
        if isinstance(data, list):
            data = {"operations": data}
        if not isinstance(data, dict) or not isinstance(data.get("operations"), list):
            plans.append({"error": "в блоке правок нет списка operations"})
            continue
        plans.append(data)
    return plans


def strip_edit_blocks(text: str) -> str:
    return BLOCK_RE.sub("", text or "").strip()


@dataclass
class EditPlan:
    summary: str
    operations: list[dict]
    lines: list[str] = field(default_factory=list)

    @classmethod
    def from_block(cls, data: dict) -> "EditPlan":
        if "error" in data:
            raise EditError(data["error"])
        ops = [op for op in data.get("operations", []) if isinstance(op, dict)]
        if not ops:
            raise EditError("в предложении нет ни одной операции")
        plan = cls(str(data.get("summary") or "Правки от ИИ-помощника"), ops)
        plan.lines = [describe(op) for op in ops]
        return plan

    # ---- applying --------------------------------------------------------------------------------
    def apply(self, doc) -> None:
        heads = spd_sheet_heads(doc)[1:]      # SPD sheets, kept on the same blocks
        state = _State(doc)
        for number, op in enumerate(self.operations, 1):
            try:
                _apply_one(state, op)
            except EditError as exc:
                raise EditError(f"операция {number} ({op.get('op', '?')}): {exc}") from None
            except (KeyError, ValueError) as exc:
                raise EditError(f"операция {number} ({op.get('op', '?')}): {exc}") from None
        try:
            renumber_structure(doc)
        except ValueError:
            pass   # numbering is cosmetic; the check shows remaining problems
        set_spd_sheet_heads(doc, heads)


class _State:
    def __init__(self, doc):
        self.doc = doc
        # Codes are resolved against the project as the model saw it.
        self.by_code = {}
        for node in doc.actions:
            self.by_code.setdefault(action_code(node), node.get("id", ""))
        self.new = {}

    def block(self, ref) -> str:
        ref = str(ref or "").strip()
        if not ref:
            raise EditError("не указан блок")
        if ref.startswith("$"):
            if ref not in self.new:
                raise EditError(f"новый блок {ref} ещё не создан")
            return self.new[ref]
        if ref in self.by_code:
            return self.by_code[ref]
        if ref.lower().startswith("id "):
            ref = ref[3:].strip()
        if any(n.get("id") == ref for n in self.doc.actions):
            return ref
        raise EditError(f"блок {ref} не найден")

    def param(self, sign) -> str:
        sign = str(sign or "").strip()
        for p in self.doc.params_node.findall("param"):
            if p.get("sign") == sign:
                return p.get("id", "")
        raise EditError(f"параметр {sign} не найден")

    def parent_of(self, ident):
        for link in self.doc.links:
            if link.get("type") == "2" and link.get("afe2") == ident:
                return link.get("afe1")
        return None


def _formal(value, default):
    if value is None or value == "":
        return default
    key = str(value).strip().lower()
    if key not in FORMAL:
        raise EditError(f"неизвестная степень формализации «{value}»")
    return FORMAL[key]


def _type(value):
    key = str(value or "элемент").strip().lower()
    if key not in TYPES:
        raise EditError(f"неизвестный тип блока «{value}» (элемент, последовательность или альтернатива)")
    return TYPES[key]


def _clean(text):
    return str(text).strip()


def _apply_one(state: _State, op: dict):
    doc = state.doc
    kind = str(op.get("op", "")).strip().lower()
    if kind == "add":
        _add(state, op)
    elif kind == "update":
        ident = state.block(op.get("block"))
        changes = {}
        if op.get("name") is not None:
            changes["name"] = _clean(op["name"])
        if op.get("mark") is not None:
            changes["mark"] = _clean(op["mark"])
        if op.get("formalization") is not None:
            changes["formalization"] = _formal(op["formalization"], None)
        if not changes:
            raise EditError("нечего менять")
        doc.update_action(ident, **changes)
    elif kind == "delete":
        ident = state.block(op.get("block"))
        _drop_links(doc, {ident} | _subtree(doc, ident))
        doc.delete_action(ident, cascade=True, cascade_content=True)
    elif kind == "move":
        ident = state.block(op.get("block"))
        parent = state.parent_of(ident)
        if parent is None:
            raise EditError("у корневого блока нет соседей")
        order = [c for c in doc.sibling_order(parent) if c != ident]
        order.insert(_position(state, order, op.get("position")), ident)
        doc.reorder_children(parent, order)
    elif kind == "conditions":
        ident = state.block(op.get("block"))
        labels = [_clean(x) for x in op.get("conditions") or []]
        set_alternative_labels(doc, ident, labels)
    elif kind == "add_param":
        _add_param(state, op)
    elif kind == "update_param":
        pid = state.param(op.get("sign"))
        changes = {}
        if op.get("name") is not None:
            changes["name"] = _clean(op["name"])
        if op.get("group") is not None:
            group = _group(op["group"])
            changes["group"] = group
            changes["number"] = _next_number(doc, group, exclude=pid)
        if changes:
            doc.update_parameter(pid, **changes)
        if op.get("object") is not None:
            doc.set_parameter_object(pid, _object(op["object"]))
    elif kind in ("link", "unlink"):
        ident = state.block(op.get("block"))
        pid = state.param(op.get("param"))
        role = ROLES.get(str(op.get("role", "")).strip().lower())
        if role is None:
            raise EditError(f"неизвестная роль «{op.get('role')}» (*, + или ?)")
        if kind == "link":
            _link(doc, ident, pid, role)
        else:
            remove_primary_link(doc, ident, pid, role)
    else:
        raise EditError(f"неизвестная операция «{op.get('op')}»")


def _subtree(doc, ident):
    kids = {}
    for link in doc.links:
        if link.get("type") == "2":
            kids.setdefault(link.get("afe1"), []).append(link.get("afe2"))
    result, stack = set(), list(kids.get(ident, []))
    while stack:
        node = stack.pop()
        result.add(node)
        stack.extend(kids.get(node, []))
    return result


def _matrix(doc):
    node = doc.root.find("./models/primaryModel/matrix")
    if node is None:
        raise EditError("в проекте нет матрицы")
    return node


def _drop_links(doc, actions):
    matrix = _matrix(doc)
    for cell in list(matrix):
        if cell.get("e1") in actions:
            matrix.remove(cell)


def _link(doc, ident, pid, role):
    node = doc.action(ident)
    if role == "?":
        if node.get("type") != "1":
            raise EditError("аргумент альтернативы «?» ставится только у альтернативы")
        matrix = _matrix(doc)
        if any(c.get("e1") == ident and c.get("e2") == pid and c.get("char") == "63" for c in matrix):
            return
        ET.SubElement(matrix, "AElement", {"e1": ident, "e3": "0", "e2": pid, "id": "0", "name": "",
                                           "char": "63", "power": "1", "type": "4"})
        return
    if node.get("type") != "0":
        raise EditError("функции и аргументы ставятся только у элементов")
    matrix = _matrix(doc)
    char = str(ord(role))
    if any(c.get("e1") == ident and c.get("e2") == pid and c.get("char") == char for c in matrix):
        return
    add_primary_link(doc, ident, pid, role)


def _position(state, order, position):
    if position in (None, "", "end"):
        return len(order)
    if position == "start":
        return 0
    if isinstance(position, dict):
        for key, offset in (("before", 0), ("after", 1)):
            if key in position:
                anchor = state.block(position[key])
                if anchor not in order:
                    raise EditError(f"{position[key]} не сосед этого блока")
                return order.index(anchor) + offset
    if isinstance(position, int):
        return max(0, min(len(order), position))
    raise EditError(f"непонятная позиция {position!r}")


def _add(state: _State, op: dict):
    doc = state.doc
    parent = state.block(op.get("parent"))
    node_type = _type(op.get("type"))
    name = _clean(op.get("name") or "")
    if not name:
        raise EditError("у нового блока нет имени")
    parent_node = doc.action(parent)
    if parent_node.get("type") == "0":
        # The parent was an element: it becomes a sequence (or an alternative).
        target = "alternative" if _type(op.get("parent_type") or "последовательность") == "1" else "sequence"
        _drop_links(doc, {parent})
        result = convert_action(doc, parent, target, child_names=["(временный)", "(временный)"])
        for temp in result["created_child_ids"]:
            doc.delete_action(temp, cascade=True)
    formal_default = {"0": "0", "1": "0", "2": "2"}[node_type]
    formal = _formal(op.get("formalization"), formal_default)
    if node_type == "2":
        formal = "2"
    elif node_type == "1":
        formal = "0"
    conditions = [_clean(x) for x in op.get("conditions") or []]
    if node_type == "1" and len(conditions) != 2:
        conditions = (conditions + ["Условие 1", "Условие 2"])[:2]
    siblings = doc.sibling_order(parent)
    index = _position(state, siblings, op.get("position"))
    ident = doc.add_action(name, action_type=node_type, formalization=formal, status="0",
                           mark=_clean(op.get("mark") or "") if node_type == "0" else "",
                           symbol=parent_node.get("symbol") or "122", parent_id=parent,
                           alternatives=conditions if node_type == "1" else ())
    order = siblings[:index] + [ident] + siblings[index:]
    doc.reorder_children(parent, order)
    _fix_status(doc, parent)
    ref = op.get("id")
    if ref:
        state.new[str(ref)] = ident


def _fix_status(doc, parent):
    node = doc.action(parent)
    node.set("status", "1" if doc.sibling_order(parent) else "0")


def _group(value):
    try:
        group = int(value)
    except (TypeError, ValueError):
        raise EditError(f"группа должна быть числом 0..9, а не «{value}»") from None
    if not 0 <= group <= 9:
        raise EditError("группа должна быть от 0 до 9")
    return str(group)


def _next_number(doc, group, exclude=None):
    numbers = [int(p.get("number", "0") or 0) for p in doc.params_node.findall("param")
               if p.get("group") == group and p.get("id") != exclude and str(p.get("number", "")).isdigit()]
    return str(max(numbers, default=0) + 1)


def _object(value):
    key = str(value).strip().lower()
    if key not in OBJECTS:
        raise EditError(f"неизвестный объект «{value}» (Узел, Сборочная единица или Деталь)")
    return OBJECTS[key]


def _add_param(state: _State, op: dict):
    doc = state.doc
    sign = _clean(op.get("sign") or "")
    if not sign or re.search(r"\s", sign):
        raise EditError("знак параметра пустой или с пробелами")
    if any(p.get("sign") == sign for p in doc.params_node.findall("param")):
        raise EditError(f"параметр {sign} уже есть")
    group = _group(op.get("group", 5))
    attributes = {"codingType": "1", "sign": sign, "name": _clean(op.get("name") or sign),
                  "number": _next_number(doc, group), "group": group}
    pid = doc.add_parameter(attributes)
    if op.get("object") is not None:
        doc.set_parameter_object(pid, _object(op["object"]))


# ---- human-readable description ---------------------------------------------------------------------
def _ref(value):
    value = str(value or "")
    return "новый блок" if value.startswith("$") else value


def describe(op: dict) -> str:
    kind = str(op.get("op", "")).lower()
    block = _ref(op.get("block"))
    if kind == "add":
        what = TYPE_NAME.get(TYPES.get(str(op.get("type", "элемент")).lower(), "0"), "блок")
        where = _where(op.get("position"))
        text = f"Добавить {what} «{op.get('name', '')}» в {_ref(op.get('parent'))}{where}"
        extra = []
        if op.get("formalization"):
            extra.append(FORMAL_NAME.get(FORMAL.get(str(op['formalization']).lower(), ""), str(op["formalization"])))
        if op.get("mark"):
            extra.append(f"Примечание: {op['mark']}")
        if op.get("conditions"):
            extra.append("ветви: " + " / ".join(map(str, op["conditions"])))
        return text + (f" ({'; '.join(extra)})" if extra else "")
    if kind == "update":
        parts = []
        if op.get("name") is not None:
            parts.append(f"имя → «{op['name']}»")
        if op.get("formalization") is not None:
            parts.append(f"степень → {FORMAL_NAME.get(FORMAL.get(str(op['formalization']).lower(), ''), op['formalization'])}")
        if op.get("mark") is not None:
            parts.append(f"Примечание → «{op['mark']}»")
        return f"Изменить {block}: " + ", ".join(parts)
    if kind == "delete":
        return f"Удалить {block} вместе с дочерними блоками"
    if kind == "move":
        return f"Переставить {block}{_where(op.get('position'))}"
    if kind == "conditions":
        return f"Условия ветвей {block}: " + " / ".join(map(str, op.get("conditions") or []))
    if kind == "add_param":
        obj = OBJECT_NAME.get(OBJECTS.get(str(op.get("object", "")).lower(), ""), "")
        return f"Новый параметр {op.get('sign')} «{op.get('name', '')}», группа {op.get('group', 5)}" + (f", {obj}" if obj else "")
    if kind == "update_param":
        return f"Изменить параметр {op.get('sign')}"
    if kind in ("link", "unlink"):
        role = ROLE_NAME.get(ROLES.get(str(op.get("role", "")).lower(), ""), op.get("role"))
        verb = "Поставить" if kind == "link" else "Убрать"
        return f"{verb} {op.get('param')} как {role} у {'нового блока' if block == 'новый блок' else block}"
    return f"Неизвестная операция {op.get('op')}"


def _where(position):
    if isinstance(position, dict):
        if "before" in position:
            return f" перед {position['before']}"
        if "after" in position:
            return f" после {position['after']}"
    if position == "start":
        return " в начало"
    return ""
