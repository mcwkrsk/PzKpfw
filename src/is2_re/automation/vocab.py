"""Vocabulary shared by the automation controller and the AI-assistant edits:
Russian/English synonyms for the domain terms, and resolvers for ids and codes.

Moved here from modules/ai_assistant/ai_assistant/edits.py in 1.5.0 so that
both use one dictionary; the assistant imports it from here.
"""
from __future__ import annotations

# Action construction kinds (ИС-2: элемент/альтернатива/последовательность/цикл).
TYPES = {"элемент": "0", "element": "0", "альтернатива": "1", "alternative": "1",
         "последовательность": "2", "sequence": "2", "цикл": "3", "iteration": "3", "loop": "3"}
TYPE_NAME = {"0": "элемент", "1": "альтернатива", "2": "последовательность", "3": "цикл"}
TYPE_EN = {"0": "elementary", "1": "alternative", "2": "sequence", "3": "iteration"}

# Formalization grades (степень формализации).
FORMAL = {"ан.": "0", "ан": "0", "аналитическая": "0", "analytic": "0", "analytical": "0", "0": "0",
          "э": "1", "эмпирическая": "1", "empirical": "1", "1": "1",
          "ал.": "2", "ал": "2", "алгоритмическая": "2", "algorithmic": "2", "2": "2",
          "с": "3", "статистическая": "3", "statistical": "3", "3": "3"}
FORMAL_NAME = {"0": "аналитическая", "1": "эмпирическая", "2": "алгоритмическая", "3": "статистическая"}

# Matrix roles: функция/аргумент/аргумент альтернативы/по умолчанию/параметр цикла.
ROLES = {"*": "*", "функция": "*", "function": "*", "+": "+", "аргумент": "+", "argument": "+",
         "?": "?", "аргумент альтернативы": "?", "alternative argument": "?",
         ".": ".", "по умолчанию": ".", "default": "."}
ROLE_NAME = {"*": "функция", "+": "аргумент", "?": "аргумент альтернативы", ".": "по умолчанию"}

# Objects (объекты курсовой): Узел (виртуальный), Сборочная единица, Деталь.
OBJECTS = {"узел": "2", "узел(виртуальный)": "2", "узел (виртуальный)": "2", "node": "2",
           "сборочная единица": "3", "се": "3", "assembly": "3", "сборочная": "3",
           "деталь": "4", "part": "4", "2": "2", "3": "3", "4": "4"}
OBJECT_NAME = {"2": "Узел", "3": "Сборочная единица", "4": "Деталь"}


class VocabError(ValueError):
    """A synonym could not be resolved; the message names the offending value."""


def resolve_kind(value, default=None):
    """«последовательность» / «sequence» / "2" -> '2'; None keeps ``default``."""
    if value is None or value == "":
        return default
    key = str(value).strip().lower()
    if key in TYPES:
        return TYPES[key]
    if key in TYPE_EN:
        return TYPE_EN[key]
    if key in ("0", "1", "2", "3"):
        return key
    raise VocabError(f"unknown action kind {value!r} (элемент/альтернатива/последовательность/цикл, "
                     f"elementary/alternative/sequence/iteration, 0/1/2/3)")


def resolve_formal(value, default=None):
    """«аналитическая» / «analytical» / "0" -> '0'; None keeps ``default``."""
    if value is None or value == "":
        return default
    key = str(value).strip().lower()
    if key in FORMAL:
        return FORMAL[key]
    raise VocabError(f"unknown formalization {value!r} (аналитическая/эмпирическая/алгоритмическая/"
                     f"статистическая, analytic/empirical/algorithmic/statistical, 0..3)")


def resolve_role(value):
    """«функция» / «+» / «argument» -> '*', '+', '?', '.'"""
    key = str(value or "").strip().lower()
    if key in ROLES:
        return ROLES[key]
    raise VocabError(f"unknown role {value!r} (* функция, + аргумент, ? аргумент альтернативы, . по умолчанию)")


def resolve_object(value):
    """«узел» / «assembly» / "3" -> object id '2'/'3'/'4'."""
    key = str(value or "").strip().lower()
    if key in OBJECTS:
        return OBJECTS[key]
    raise VocabError(f"unknown object {value!r} (Узел, Сборочная единица, Деталь; node/assembly/part, 2/3/4)")


def action_by_ref(doc, ref):
    """An action by record id ('12') or by code ('z11', case-insensitive); None if absent."""
    from ..specifications import action_code
    ref = str(ref or "").strip()
    if not ref:
        return None
    node = doc.action(ref) if _id_exists(doc, ref) else None
    if node is not None:
        return node
    lowered = ref.lower()
    for candidate in doc.actions:
        if action_code(candidate).lower() == lowered:
            return candidate
    return None


def action_id(doc, ref):
    """The record id of an action given by id or code; None if absent."""
    node = action_by_ref(doc, ref)
    return node.get("id") if node is not None else None


def _id_exists(doc, ident):
    try:
        doc.action(ident)
        return True
    except Exception:
        return False


def parameter_by_ref(doc, ref):
    """A parameter by record id or by sign (D1, sigmaH...); None if absent."""
    from ..specifications import parameter_code
    ref = str(ref or "").strip()
    if not ref:
        return None
    params = doc.params_node.findall("param")
    for p in params:
        if p.get("id", "") == ref:
            return p
    lowered = ref.lower()
    for p in params:
        if str(p.get("sign", "")).lower() == lowered or parameter_code(p).lower() == lowered:
            return p
    return None


def parameter_id(doc, ref):
    node = parameter_by_ref(doc, ref)
    return node.get("id") if node is not None else None


def object_by_ref(doc, ref):
    """An object by record id or by name («Узел», «Сборочная единица», «Деталь»); None if absent."""
    ref = str(ref or "").strip()
    if not ref:
        return None
    objects = list(doc.objects_node)
    for o in objects:
        if o.get("id", "") == ref:
            return o
    lowered = ref.lower()
    for o in objects:
        if str(o.get("name", "")).lower() == lowered:
            return o
    return None