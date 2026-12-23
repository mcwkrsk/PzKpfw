"""WERDEN bridge over an open PzKpfw project (since 1.4.1).

A small, deliberate subset of WERDEN (see docs/werden in the ORGANISM
materials) mapped onto the editable IS-2 document instead of a fresh
interpreter state:

- the ``ProjectDocument`` is the state ``Sigma``: actions (``pd``),
  parameters and objects are nodes (all confirmed -- they are what the
  opened file says), composition/sibling links and matrix cells are edges;
- modes are effect grades exactly as in WERDEN: Expressive (0) only reads,
  Cognitive (1) only records hypothesis proposals in an in-memory overlay
  that is never written to the document, Executable (2) runs ``act`` tools;
- a whole program is one transaction: it executes on ``doc.clone()`` and
  the original document is untouched unless the caller adopts the staged
  clone (``apply_program`` does that, mirroring ``session.change``);
- every ``act`` tool is a registry descriptor (Pre/Trans/Post/cost/idem)
  over existing ``ProjectDocument`` methods; a tool that would introduce
  new ``validate()`` issues fails with ``POST_FAILED`` and rolls back;
- nothing here writes files or changes the ``.is2`` format: saving stays
  with the editor, and undo stays with ``SnapshotHistory``.

Unsupported in this subset (``UNSUPPORTED`` error, never silently ignored):
``def``/``call``, ``if``/``foreach``, macros, alternatives, ``commit_revision``
and schema migration. Parsing several statements without ``;`` separators
and ``mode`` directives mid-program follows the WERDEN examples.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from .document import ACTION_FIELDS, ProjectDocument

__all__ = [
    "MODES", "WerdenError", "WerdenResult", "ToolSpec", "WERDEN_TOOLS",
    "state_hash", "project_state", "parse_program", "grade_of",
    "run_transaction", "apply_program", "apply_tool",
]

MODES = {"Expressive": 0, "Cognitive": 1, "Executable": 2}
_MODE_ALIASES = {"E": "Expressive", "C": "Cognitive", "X": "Executable", **{k.lower(): k for k in MODES}}

GRADE_ZERO = {"obs", "ask", "exists", "select", "count"}
GRADE_ONE = {"hyp", "relate", "retract_hyp", "split_ctx", "merge_ctx"}


class WerdenError(ValueError):
    """A WERDEN refusal with a closed error code; the document is unchanged."""

    def __init__(self, code: str, message: str = ""):
        self.code = code
        super().__init__(f"{code}: {message}" if message else code)


def _mode_name(mode: str) -> str:
    raw = str(mode).strip()
    if raw in MODES:
        return raw
    name = _MODE_ALIASES.get(raw) or _MODE_ALIASES.get(raw.lower())
    if name is None:
        raise WerdenError("UNKNOWN_MODE", f"mode must be one of {sorted(MODES)}, got {mode!r}")
    return name


def state_hash(doc: ProjectDocument) -> str:
    """Deterministic hash of the semantic tree (formatting-insensitive)."""
    return hashlib.sha256(repr(doc.semantic_snapshot()).encode("utf-8")).hexdigest()


def _sort_key(ident: str):
    return (0, int(ident), "") if str(ident).isdigit() else (1, 0, str(ident))


def project_state(doc: ProjectDocument) -> dict[str, Any]:
    """The Sigma projection of an open document: nodes, edges and counts.

    Everything present in the file is ``conf``; hypotheses live only in the
    Cognitive overlay of a run, never here.
    """
    actions = {
        node.get("id", ""): {
            "kind": "ACTION", "status": "conf", "name": node.get("name", ""),
            "type": node.get("type"), "formalization": node.get("formalization"),
        }
        for node in doc.actions
    }
    params = {
        node.get("id", ""): {
            "kind": "PARAMETER", "status": "conf", "sign": node.get("sign", ""),
            "name": node.get("name", ""), "object": node.get("o"),
        }
        for node in doc.params_node.findall("param")
    }
    objects = {
        node.get("id", ""): {"kind": "OBJECT", "status": "conf", "name": node.get("name", "")}
        for node in list(doc.objects_node)
    }
    edges: list[tuple[str, str, str]] = []
    for link in doc.links:
        rel = {"2": "composition", "3": "sibling"}.get(link.get("type", ""), f"link{link.get('type')}")
        edges.append((link.get("afe1", ""), link.get("afe2", ""), rel))
    matrix = doc.root.find("models/primaryModel/matrix")
    if matrix is not None:
        for cell in matrix:
            if isinstance(cell.tag, str):
                edges.append((cell.get("e1", ""), cell.get("e2", ""), f"matrix:{cell.get('char', '')}"))
    for param_id, object_id in doc.parameter_object_references():
        edges.append((param_id, object_id, "object"))
    return {
        "hash": state_hash(doc),
        "nodes": {**actions, **params, **objects},
        "actions": actions, "parameters": params, "objects": objects,
        "edges": sorted(edges, key=lambda e: (_sort_key(e[0]), _sort_key(e[1]), e[2])),
        "counts": {"actions": len(actions), "parameters": len(params),
                   "objects": len(objects), "edges": len(edges)},
        "issues": doc.validate(deep=False),
    }


# ---------------------------------------------------------------------------------- lexer/parser

_TOKEN_RE = re.compile(r'''
    (?P<string>"[^"\n]*")
  | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<number>\d+)
  | (?P<punct>[();,:=*+.])
''', re.VERBOSE)


def _tokenize(text: str) -> list[tuple[str, str]]:
    toks: list[tuple[str, str]] = []
    pos = 0
    while pos < len(text):
        ch = text[pos]
        if ch.isspace():
            pos += 1
            continue
        if text.startswith("//", pos):
            end = text.find("\n", pos)
            pos = len(text) if end < 0 else end + 1
            continue
        m = _TOKEN_RE.match(text, pos)
        if not m:
            raise WerdenError("LEX_ERROR", f"unexpected character {ch!r} at {pos}")
        kind = m.lastgroup or "ident"
        value = m.group()
        toks.append(("lit", value[1:-1]) if kind == "string" else (kind, value))
        pos = m.end()
    return toks


class _Parser:
    def __init__(self, toks):
        self.toks, self.pos = toks, 0

    def peek(self, ahead=0):
        i = self.pos + ahead
        return self.toks[i] if i < len(self.toks) else (None, None)

    def eat(self, value=None):
        kind, tok = self.peek()
        if tok is None:
            raise WerdenError("PARSE_ERROR", "unexpected end of program")
        if value is not None and tok != value:
            raise WerdenError("PARSE_ERROR", f"expected {value!r}, got {tok!r}")
        self.pos += 1
        return tok

    def at_mode_directive(self) -> bool:
        if self.peek() != ("ident", "mode") or self.peek(1)[0] != "ident":
            return False
        token = self.peek(1)[1]
        return token in MODES or _MODE_ALIASES.get(token) is not None \
            or _MODE_ALIASES.get(token.lower()) is not None

    def exprs(self) -> list[tuple]:
        out = [self.primary()]
        while self.peek() == ("punct", ";"):
            self.eat(";")
            if self.peek()[0] is None or self.peek() == ("punct", ")") or self.at_mode_directive():
                break
            out.append(self.primary())
        return out

    def primary(self) -> tuple:
        if self.peek() == ("punct", "("):
            self.eat("(")
            inner = self.exprs()
            self.eat(")")
            return ("seq", *inner)
        kind, name = self.peek()
        if kind not in ("ident", "number"):
            raise WerdenError("PARSE_ERROR", f"expected a constructor, got {name!r}")
        self.eat()
        self.eat("(")
        if name == "seq":
            inner = self.exprs()
            self.eat(")")
            return ("seq", *inner)
        args: list = []
        if self.peek() != ("punct", ")"):
            while True:
                args.append(self.arg())
                if self.peek() == ("punct", ","):
                    self.eat(",")
                    continue
                break
        self.eat(")")
        return _normalize(name, args)

    def arg(self):
        kind, tok = self.peek()
        if kind == "lit":
            self.eat()
            return ("lit", tok)
        if kind == "punct" and tok in "*+.":
            self.eat()
            return ("atom", tok)
        if kind in ("ident", "number"):
            if self.peek(1) == ("punct", ":"):
                self.eat(); self.eat(":")
                _k, type_name = self.peek()
                self.eat()
                return ("typed", tok, type_name)
            if self.peek(1) == ("punct", "("):
                return self.primary()
            self.eat()
            return ("atom", tok)
        raise WerdenError("PARSE_ERROR", f"expected an argument, got {tok!r}")


def _normalize(name: str, args: list) -> tuple:
    if name == "assert" and args and args[0][0] == "typed":
        prov = _atom(args[1]) if len(args) > 1 else "manual"
        return ("assert", args[0][1], args[0][2], prov)
    if name == "hyp" and args:
        first = args[0]
        if isinstance(first, tuple) and first and first[0] == "assert":
            return ("hyp", first)
        if first[0] == "typed":
            prov = _atom(args[1]) if len(args) > 1 else "manual"
            return ("hyp", ("assert", first[1], first[2], prov))
    return (name, *args)


def parse_program(text: str) -> list[tuple[str | None, list[tuple]]]:
    """Split into (mode-or-None, expressions) segments at ``mode`` directives."""
    parser = _Parser(_tokenize(text))
    segments: list[tuple[str | None, list[tuple]]] = []
    mode: str | None = None
    current: list[tuple] = []
    while parser.peek()[0] is not None:
        if parser.at_mode_directive():
            if current:
                segments.append((mode, current))
                current = []
            parser.eat("mode")
            mode = _mode_name(parser.eat())
            continue
        current.extend(parser.exprs())
    if current:
        segments.append((mode, current))
    return segments


def _atom(arg) -> str:
    if isinstance(arg, tuple) and arg and arg[0] in ("atom", "lit"):
        return str(arg[1])
    raise WerdenError("PARSE_ERROR", f"expected a plain argument, got {arg!r}")


def grade_of(expr: tuple) -> int:
    name = expr[0]
    if name == "seq":
        return max((grade_of(child) for child in expr[1:]), default=0)
    if name in GRADE_ZERO:
        return 0
    if name in GRADE_ONE or name == "hyp":
        return 1
    if name == "act":
        return 2
    raise WerdenError("UNSUPPORTED", f"constructor {name!r} is not in the PzKpfw WERDEN subset")


# ---------------------------------------------------------------------------------- tool registry

@dataclass(frozen=True)
class ToolSpec:
    pre: str
    post: str
    perm: str = "core.write"
    steps: int = 1
    idem: str = ""
    func: Callable[..., Any] | None = None
    check: Callable[..., bool] | None = None


def _args(args) -> list[str]:
    return [_atom(a) for a in args]


def _need(args: list[str], count: int, tool: str, exact: bool = False):
    if (len(args) != count) if exact else (len(args) < count):
        raise WerdenError("PRECONDITION_FAILED", f"{tool}: wrong number of arguments {args!r}")


def _tool_rename_action(doc: ProjectDocument, args, kwargs=None) -> str:
    vals = _args(args); _need(vals, 2, "rename_action", exact=True)
    doc.update_action(vals[0], name=vals[1])
    return f"rename_action: {vals[0]} -> {vals[1]!r}"


_ACTION_DOMAINS = {"type": {"0", "1", "2", "3"}, "formalization": {"0", "1", "2", "3"},
                   "status": {"0", "1"}}


def _check_action_domain(field_name, value):
    if value is None:
        return
    allowed = _ACTION_DOMAINS.get(field_name)
    if allowed is not None and str(value) not in allowed:
        raise WerdenError("PRECONDITION_FAILED",
                          f"set_action: {field_name}={value!r} is outside {sorted(allowed)}")


def _tool_set_action(doc: ProjectDocument, args, kwargs=None) -> str:
    # Internal callers may pass value=... verbatim (None removes the attribute,
    # "" sets it empty); the text form uses the atom "none" for removal.
    kw = kwargs or {}
    if "value" in kw:
        vals = _args(args); _need(vals, 2, "set_action", exact=True)
        value = kw["value"]
    else:
        vals = _args(args); _need(vals, 3, "set_action", exact=True)
        value = None if vals[2] == "none" else vals[2]
    field_name = vals[1]
    if field_name not in ACTION_FIELDS:
        raise WerdenError("PRECONDITION_FAILED", f"set_action: unsupported field {field_name!r}")
    _check_action_domain(field_name, value)
    doc.update_action(vals[0], **{field_name: value})
    return f"set_action: {vals[0]}.{field_name}={value!r}"


def _tool_add_action(doc: ProjectDocument, args, kwargs=None):
    vals = _args(args); _need(vals, 2, "add_action")
    kw = kwargs or {}
    parent = kw["parent_id"] if "parent_id" in kw else (vals[2] if len(vals) > 2 else None)
    _check_action_domain("type", vals[1])
    _check_action_domain("formalization", kw.get("formalization", "0"))
    _check_action_domain("status", kw.get("status", "0"))
    new_id = doc.add_action(
        vals[0], action_type=vals[1], parent_id=parent,
        formalization=kw.get("formalization", "0"), status=kw.get("status", "0"),
        mark=kw.get("mark", ""), symbol=kw.get("symbol"), level=kw.get("level"),
        number=kw.get("number"), alternatives=kw.get("alternatives", ()),
    )
    return f"add_action: {new_id} {vals[0]!r} type={vals[1]}", new_id


def _tool_add_child(doc: ProjectDocument, args, kwargs=None) -> str:
    vals = _args(args); _need(vals, 2, "add_child", exact=True)
    doc.append_child(vals[0], vals[1])
    return f"add_child: {vals[0]} > {vals[1]}"


def _tool_delete_action(doc: ProjectDocument, args, kwargs=None) -> str:
    vals = _args(args); _need(vals, 1, "delete_action", exact=True)
    kw = kwargs or {}
    doc.delete_action(vals[0], cascade=bool(kw.get("cascade", False)),
                      cascade_content=bool(kw.get("cascade_content", False)))
    return f"delete_action: {vals[0]}"


def _tool_add_parameter(doc: ProjectDocument, args, kwargs=None):
    kw = kwargs or {}
    if "attrs" in kw:
        attrs = {str(k): str(v) for k, v in dict(kw["attrs"]).items()}
    else:
        vals = _args(args); _need(vals, 1, "add_parameter")
        attrs = {"sign": vals[0]}
        if len(vals) > 1:
            attrs["name"] = vals[1]
    if attrs.get("sign") and any(p.get("sign") == attrs["sign"] for p in doc.params_node.findall("param")):
        raise WerdenError("PRECONDITION_FAILED", f"add_parameter: sign {attrs['sign']!r} is already used")
    new_id = doc.add_parameter(attrs)
    return f"add_parameter: {new_id} sign={attrs.get('sign', '')!r}", new_id


def _tool_update_parameter(doc: ProjectDocument, args, kwargs=None) -> str:
    kw = kwargs or {}
    if "value" in kw:
        vals = _args(args); _need(vals, 2, "update_parameter", exact=True)
        value = kw["value"]
    else:
        vals = _args(args); _need(vals, 3, "update_parameter", exact=True)
        value = None if vals[2] == "none" else vals[2]
    if vals[1] == "id":
        raise WerdenError("PRECONDITION_FAILED", "update_parameter: record IDs are immutable")
    if vals[1] == "sign" and value is not None:
        for other in doc.params_node.findall("param"):
            if other.get("id") != vals[0] and other.get("sign") == str(value):
                raise WerdenError("PRECONDITION_FAILED",
                                  f"update_parameter: sign {value!r} is already used by parameter {other.get('id')!r}")
    doc.update_parameter(vals[0], **{vals[1]: value})
    return f"update_parameter: {vals[0]}.{vals[1]}={value!r}"


def _tool_set_parameter_object(doc: ProjectDocument, args, kwargs=None) -> str:
    vals = _args(args); _need(vals, 2, "set_parameter_object", exact=True)
    doc.set_parameter_object(vals[0], None if vals[1] in ("none", "0") else vals[1])
    return f"set_parameter_object: {vals[0]}.o={vals[1]!r}"


def _tool_add_object(doc: ProjectDocument, args, kwargs=None):
    vals = _args(args); _need(vals, 1, "add_object", exact=True)
    new_id = doc.add_object(vals[0])
    return f"add_object: {new_id} {vals[0]!r}", new_id


def _tool_reorder(doc: ProjectDocument, args, kwargs=None) -> str:
    vals = _args(args); _need(vals, 2, "reorder")  # parent plus at least one child id
    doc.reorder_children(vals[0], vals[1:])
    return f"reorder: {vals[0]} <- {', '.join(vals[1:])}"


def _tool_delete_parameter(doc: ProjectDocument, args, kwargs=None) -> str:
    vals = _args(args); _need(vals, 1, "delete_parameter", exact=True)
    doc.delete_parameter(vals[0])
    return f"delete_parameter: {vals[0]}"


def _tool_delete_object(doc: ProjectDocument, args, kwargs=None) -> str:
    vals = _args(args); _need(vals, 1, "delete_object", exact=True)
    kw = kwargs or {}
    doc.delete_object(vals[0], clear_parameter_references=bool(kw.get("clear_parameter_references", False)))
    return f"delete_object: {vals[0]}"


def _matrix_node(doc: ProjectDocument):
    node = doc.root.find("./models/primaryModel/matrix")
    if node is None:
        raise WerdenError("PRECONDITION_FAILED", "project has no primaryModel/matrix")
    return node


def _tool_add_matrix_link(doc: ProjectDocument, args, kwargs=None) -> str:
    vals = _args(args); _need(vals, 3, "add_matrix_link")
    kw = kwargs or {}
    from .specifications import add_primary_link
    if kw.get("if_absent"):
        matrix = _matrix_node(doc)
        char = str(ord(vals[2]))
        if any(c.get("e1") == vals[0] and c.get("e2") == vals[1] and c.get("char") == char for c in matrix):
            return f"add_matrix_link: {vals[0]} {vals[1]} {vals[2]!r} (already present)"
    power = kw.get("power", vals[3] if len(vals) > 3 else 1)
    add_primary_link(doc, vals[0], vals[1], vals[2], power=power)
    return f"add_matrix_link: {vals[0]} -{vals[2]}-> {vals[1]} power={power}"


def _tool_remove_matrix_link(doc: ProjectDocument, args, kwargs=None) -> str:
    vals = _args(args); _need(vals, 3, "remove_matrix_link", exact=True)
    from .specifications import remove_primary_link
    remove_primary_link(doc, vals[0], vals[1], vals[2])
    return f"remove_matrix_link: {vals[0]} -{vals[2]}-> {vals[1]}"


def _tool_set_matrix_link_power(doc: ProjectDocument, args, kwargs=None):
    vals = _args(args); _need(vals, 3, "set_matrix_link_power")
    kw = kwargs or {}
    power = kw.get("power", vals[3] if len(vals) > 3 else None)
    if power is None:
        raise WerdenError("PRECONDITION_FAILED", "set_matrix_link_power: power is required")
    from .specifications import set_primary_link_power
    value = set_primary_link_power(doc, vals[0], vals[1], vals[2], power)
    return f"set_matrix_link_power: {vals[0]} -{vals[2]}-> {vals[1]} power={value}", str(value)


def _tool_add_alternative_argument(doc: ProjectDocument, args, kwargs=None) -> str:
    # The "?" cell (char 63) is written only on an alternative (type 1); this
    # mirrors the shape the AI-assistant edits have always produced.
    vals = _args(args); _need(vals, 2, "add_alternative_argument", exact=True)
    node = doc.action(vals[0])
    doc.parameter(vals[1])
    if node.get("type") != "1":
        raise WerdenError("PRECONDITION_FAILED", "add_alternative_argument: action is not an alternative (type 1)")
    matrix = _matrix_node(doc)
    if any(c.get("e1") == vals[0] and c.get("e2") == vals[1] and c.get("char") == "63" for c in matrix):
        return f"add_alternative_argument: {vals[0]} ? {vals[1]} (already present)"
    import xml.etree.ElementTree as ET
    ET.SubElement(matrix, "AElement", {"e1": vals[0], "e3": "0", "e2": vals[1], "id": "0", "name": "",
                                      "char": "63", "power": "1", "type": "4"})
    return f"add_alternative_argument: {vals[0]} ? {vals[1]}"


def _tool_drop_matrix_links(doc: ProjectDocument, args, kwargs=None) -> str:
    vals = _args(args); _need(vals, 1, "drop_matrix_links")
    targets = set(vals)
    matrix = _matrix_node(doc)
    removed = 0
    for cell in list(matrix):
        if cell.get("e1") in targets:
            matrix.remove(cell)
            removed += 1
    return f"drop_matrix_links: {removed} cell(s) for {', '.join(sorted(targets, key=_sort_key))}"


def _tool_set_alternative_labels(doc: ProjectDocument, args, kwargs=None) -> str:
    vals = _args(args); _need(vals, 1, "set_alternative_labels")
    from .coursework import set_alternative_labels
    set_alternative_labels(doc, vals[0], vals[1:])
    return f"set_alternative_labels: {vals[0]} <- {' / '.join(vals[1:])}"


def _check_rename(doc, args, kwargs=None):
    return doc.action(_args(args)[0]).get("name") == _args(args)[1]


def _check_add_child(doc, args, kwargs=None):
    vals = _args(args)
    return vals[1] in doc.composition_children(vals[0])


def _check_set_parameter_object(doc, args, kwargs=None):
    vals = _args(args)
    current = doc.parameter(vals[0]).get("o")
    return (current in (None, "", "0")) if vals[1] in ("none", "0") else current == vals[1]


WERDEN_TOOLS: dict[str, ToolSpec] = {
    "rename_action": ToolSpec("action exists", "action name changed", steps=1, idem="action(id)+name",
                              func=_tool_rename_action, check=_check_rename),
    "set_action": ToolSpec("action exists; field in ACTION_FIELDS", "attribute changed", steps=1,
                           idem="action(id)+field", func=_tool_set_action),
    "add_action": ToolSpec("parent exists if given", "new action present", steps=2, idem="none (new id)",
                           func=_tool_add_action),
    "add_child": ToolSpec("both actions exist; child has no parent; no cycle", "composition link present",
                          steps=2, idem="composition(parent,child)", func=_tool_add_child, check=_check_add_child),
    "delete_action": ToolSpec("action exists; children only with cascade=True (internal kwarg)",
                              "action absent", steps=2, idem="action(id)", func=_tool_delete_action),
    "add_parameter": ToolSpec("attributes sane; @o object exists if given", "new parameter present", steps=1,
                              idem="none (new id)", func=_tool_add_parameter),
    "update_parameter": ToolSpec("parameter exists; field != id", "attribute changed", steps=1,
                                 idem="parameter(id)+field", func=_tool_update_parameter),
    "set_parameter_object": ToolSpec("parameter and object exist (or none)", "parameter @o updated", steps=1,
                                     idem="parameter(id)+object", func=_tool_set_parameter_object,
                                     check=_check_set_parameter_object),
    "add_object": ToolSpec("name given", "new object present", steps=1, idem="none (new id)", func=_tool_add_object),
    "reorder": ToolSpec("parent exists; ids are its children", "sibling order changed", steps=1,
                        idem="children(parent)+order", func=_tool_reorder),
    "delete_parameter": ToolSpec("parameter exists; unreferenced in matrix/content", "parameter absent",
                                 steps=1, idem="parameter(id)", func=_tool_delete_parameter),
    "delete_object": ToolSpec("object exists; references cleared only with kwarg",
                              "object absent", steps=1, idem="object(id)", func=_tool_delete_object),
    "add_matrix_link": ToolSpec("action type 0 and parameter exist; link absent (or if_absent kwarg)",
                                "matrix cell present", steps=2, idem="matrix(action,param,marker)",
                                func=_tool_add_matrix_link),
    "remove_matrix_link": ToolSpec("exactly one matching matrix cell", "matrix cell absent", steps=1,
                                   idem="matrix(action,param,marker)", func=_tool_remove_matrix_link),
    "set_matrix_link_power": ToolSpec("exactly one matching matrix cell", "power updated", steps=1,
                                      idem="matrix(action,param,marker)+power", func=_tool_set_matrix_link_power),
    "add_alternative_argument": ToolSpec("action type 1 and parameter exist", "char-63 cell present",
                                         steps=2, idem="matrix(alt,param,?)", func=_tool_add_alternative_argument),
    "drop_matrix_links": ToolSpec("matrix present", "no cells for given actions", steps=2,
                                  idem="matrix(actions)", func=_tool_drop_matrix_links),
    "set_alternative_labels": ToolSpec("action is an alternative", "branch labels updated", steps=1,
                                       idem="alts(action)+labels", func=_tool_set_alternative_labels),
}

_CREATED_TOOLS = {"add_action", "add_parameter", "add_object"}


def _execute_tool(doc: ProjectDocument, tool: str, args, operations: list[str], kwargs=None):
    """Run one registry tool; returns its value (created id / power) or None."""
    spec = WERDEN_TOOLS.get(tool)
    if spec is None:
        raise WerdenError("UNKNOWN_TOOL", f"{tool!r} is not in the PzKpfw ToolReg {sorted(WERDEN_TOOLS)}")
    assert spec.func is not None
    try:
        outcome = spec.func(doc, args, kwargs or {})
    except WerdenError:
        raise
    except Exception as exc:  # KeyError / ValueError / ProjectFormatError from ProjectDocument
        raise WerdenError("PRECONDITION_FAILED", f"{tool}: {exc}") from exc
    label, value = outcome if isinstance(outcome, tuple) else (outcome, None)
    if spec.check is not None:
        try:
            ok = spec.check(doc, args, kwargs or {})
        except Exception:
            ok = False
        if not ok:
            raise WerdenError("POST_FAILED", f"{tool}: expected {spec.post}")
    operations.append(label)
    return value


# ---------------------------------------------------------------------------------- queries

def _ids(doc: ProjectDocument) -> dict[str, set[str]]:
    return {
        "action": {n.get("id", "") for n in doc.actions},
        "parameter": {n.get("id", "") for n in doc.params_node.findall("param")},
        "object": {n.get("id", "") for n in list(doc.objects_node)},
    }


def _query_value(doc: ProjectDocument, expr: tuple, overlay: dict) -> Any:
    name = expr[0]
    if name == "count":
        if len(expr) != 2:
            raise WerdenError("PARSE_ERROR", "count takes exactly one query")
        value = _query_value(doc, expr[1], overlay)
        if not isinstance(value, (list, tuple, set)):
            raise WerdenError("PARSE_ERROR", "count expects a select() query")
        return len(value)
    if name not in ("exists", "select") or len(expr) != 2:
        raise WerdenError("UNSUPPORTED", f"query {name!r} is not supported")
    arg = expr[1]
    if not (isinstance(arg, tuple) and arg and arg[0] == "typed"):
        raise WerdenError("PARSE_ERROR", f"{name} expects a typed argument like node:12")
    kind, value = arg[1], arg[2]
    ids = _ids(doc)
    if kind == "status":
        matched = sorted(ids["action"], key=_sort_key) if value == "conf" else []
    elif kind == "type":
        matched = sorted((n.get("id", "") for n in doc.actions if n.get("type") == value), key=_sort_key)
    elif kind in ("node", "action"):
        matched = [value] if value in ids["action"] or value in overlay else []
    elif kind in ("parameter", "param"):
        matched = [value] if value in ids["parameter"] else []
    elif kind == "object":
        matched = [value] if value in ids["object"] else []
    elif kind == "kind":
        bucket = {"action": "action", "parameter": "parameter", "param": "parameter", "object": "object"}.get(value)
        matched = sorted(ids[bucket], key=_sort_key) if bucket else []
    else:
        raise WerdenError("UNSUPPORTED", f"query kind {kind!r} is not supported")
    return bool(matched) if name == "exists" else matched


def _obs_lines(doc: ProjectDocument, rel: str) -> list[str]:
    if rel in ("composition", "sibling"):
        want = "2" if rel == "composition" else "3"
        return [f"{l.get('afe1')} -{rel}-> {l.get('afe2')}" for l in doc.links if l.get("type") == want]
    if rel == "matrix":
        matrix = doc.root.find("models/primaryModel/matrix")
        if matrix is None:
            return []
        return [f"{c.get('e1')} -matrix[{c.get('char', '')}]-> {c.get('e2')}"
                for c in matrix if isinstance(c.tag, str)]
    if rel == "object":
        return [f"{p} -object-> {o}" for p, o in doc.parameter_object_references()]
    if rel in ("actions", "nodes"):
        return [f"{n.get('id')}:ACTION {n.get('name', '')}".rstrip() for n in doc.actions]
    if rel in ("params", "parameters"):
        return [f"{n.get('id')}:PARAMETER {n.get('sign', '')}".rstrip()
                for n in doc.params_node.findall("param")]
    if rel == "objects":
        return [f"{n.get('id')}:OBJECT {n.get('name', '')}".rstrip() for n in list(doc.objects_node)]
    raise WerdenError("UNKNOWN_RELATION", f"obs({rel}) is not a known PzKpfw relation")


def _ask_lines(doc: ProjectDocument, arg, overlay: dict) -> list[str]:
    if isinstance(arg, tuple) and arg and arg[0] in ("exists", "select", "count"):
        value = _query_value(doc, arg, overlay)
        if isinstance(value, bool):
            return [f"exists: {'yes' if value else 'no'}"]
        if isinstance(value, int):
            return [f"count: {value}"]
        return list(value) or ["(empty)"]
    topic = _atom(arg)
    state = project_state(doc)
    if topic == "contradictions":
        return state["issues"] or ["contradictions: none"]
    bucket = {"nodes": "actions", "actions": "actions", "params": "parameters",
              "parameters": "parameters", "objects": "objects"}.get(topic)
    if bucket:
        return [f"{bucket}: {state['counts'][bucket]}"]
    if topic == "links":
        return [f"links: {len(doc.links)}"]
    if topic == "hypotheses":
        return [f"hyp: {key}:{spec[0]} ({spec[1]})" for key, spec in sorted(overlay.items())] or ["hypotheses: none"]
    raise WerdenError("UNKNOWN_QUESTION", f"ask({topic}) is not supported")


# ---------------------------------------------------------------------------------- execution

@dataclass
class WerdenResult:
    outputs: tuple[str, ...] = ()
    proposals: tuple[str, ...] = ()
    operations: tuple[str, ...] = ()
    pending: tuple[tuple[str, str], ...] = ()
    hypotheses: dict[str, tuple[str, str]] = field(default_factory=dict)
    hash_before: str = ""
    hash_after: str = ""
    changed: bool = False
    created_id: str | None = None  # id created by the last add_* tool, if any
    value: str | None = None       # tool value (e.g. new matrix power), if any
    document: ProjectDocument | None = field(default=None, repr=False)


class _Run:
    def __init__(self, max_steps: int):
        self.outputs: list[str] = []
        self.proposals: list[str] = []
        self.operations: list[str] = []
        self.pending: list[tuple[str, str]] = []
        self.hypotheses: dict[str, tuple[str, str]] = {}
        self.steps = 0
        self.max_steps = max_steps
        self.created_id: str | None = None
        self.value: str | None = None
        self.tool_kwargs: dict | None = None  # internal apply_tool kwargs for the single act

    def spend(self, cost: int = 1):
        self.steps += cost
        if self.steps > self.max_steps:
            raise WerdenError("RESOURCE_EXHAUSTED", f"step budget {self.max_steps} exceeded")


def _precheck(expr: tuple, mode_grade: int, path: str = "program"):
    if grade_of(expr) > mode_grade:
        raise WerdenError("GRADE_EXCEEDED", f"{path}: grade {grade_of(expr)} is not allowed in this mode")


def _exec(doc: ProjectDocument, expr: tuple, run: _Run, baseline_issues: set[str]) -> None:
    name = expr[0]
    if name == "seq":
        for child in expr[1:]:
            _exec(doc, child, run, baseline_issues)
        return
    run.spend(2 if name == "act" else 1)
    if name == "obs":
        run.outputs.extend(_obs_lines(doc, _atom(expr[1])))
    elif name == "ask":
        run.outputs.extend(_ask_lines(doc, expr[1], run.hypotheses))
    elif name in ("exists", "select", "count"):
        value = _query_value(doc, expr, run.hypotheses)
        if isinstance(value, bool):
            run.outputs.append(f"{name}: {'yes' if value else 'no'}")
        elif isinstance(value, int):
            run.outputs.append(f"count: {value}")
        else:
            run.outputs.extend(value or ["(empty)"])
    elif name == "hyp":
        assert_expr = expr[1]
        if not (isinstance(assert_expr, tuple) and assert_expr and assert_expr[0] == "assert"):
            raise WerdenError("PARSE_ERROR", "hyp expects hyp(assert(id:TYPE, prov))")
        _tag, ident, type_name, prov = assert_expr
        known = set().union(*_ids(doc).values())
        if ident in run.hypotheses:
            raise WerdenError("DUPLICATE_HYP", f"hypothesis {ident!r} already proposed")
        if ident in known:
            raise WerdenError("ID_OCCUPIED", f"{ident!r} already exists in the project")
        run.hypotheses[ident] = (type_name, prov)
        run.proposals.append(f"hyp: {ident}:{type_name} ({prov})")
    elif name == "relate":
        vals = _args(expr[1:])
        _need(vals, 3, "relate", exact=True)
        known = set().union(*_ids(doc).values()) | set(run.hypotheses)
        missing = [v for v in vals[:2] if v not in known]
        if missing:
            raise WerdenError("PRECONDITION_FAILED", f"relate: unknown endpoint(s) {missing}")
        run.proposals.append(f"relate: {vals[0]} -{vals[2]}-> {vals[1]}")
    elif name == "retract_hyp":
        ident = _atom(expr[1])
        if ident not in run.hypotheses:
            raise WerdenError("HYP_NOT_FOUND", f"no hypothesis {ident!r} in the overlay")
        del run.hypotheses[ident]
        run.proposals.append(f"retract_hyp: {ident}")
    elif name in ("split_ctx", "merge_ctx"):
        pending = (name, _atom(expr[1]))
        run.pending.append(pending)
        run.proposals.append(f"{pending[0]}: {pending[1]}")
    elif name == "act":
        tool = _atom(expr[1])
        spec = WERDEN_TOOLS.get(tool)
        if spec is not None:
            run.spend(spec.steps - 1)  # the base step was already spent above
        tool_value = _execute_tool(doc, tool, expr[2:], run.operations, run.tool_kwargs)
        if tool in _CREATED_TOOLS:
            run.created_id = tool_value
        elif tool_value is not None:
            run.value = tool_value
        new_issues = set(doc.validate(deep=False)) - baseline_issues
        if new_issues:
            raise WerdenError("POST_FAILED", f"{tool} introduced validation issues: {sorted(new_issues)}")
    else:  # pragma: no cover - _precheck rejects unknown constructors first
        raise WerdenError("UNSUPPORTED", f"constructor {name!r}")


def run_transaction(doc: ProjectDocument, text: str, *, mode: str = "Executable",
                    max_steps: int = 1000) -> WerdenResult:
    """Run a WERDEN program as one transaction on a clone of ``doc``.

    The passed document is never mutated. On success ``result.document``
    holds the staged clone (adopt it via ``apply_program`` or, in the
    editor, through the module ``preview_change`` path); on any
    ``WerdenError`` nothing is applied anywhere -- the WERDEN ``seq``
    atomicity rule, with PzKpfw undo handled by the caller afterwards.
    """
    default_mode = _mode_name(mode)
    segments = parse_program(text)
    if not any(exprs for _m, exprs in segments):
        raise WerdenError("EMPTY_PROGRAM", "nothing to run")
    return _run_core(doc, segments, default_mode, max_steps)


def _run_core(doc: ProjectDocument, segments, default_mode: str, max_steps: int,
              tool_kwargs=None) -> WerdenResult:
    work = doc.clone()
    baseline_issues = set(work.validate(deep=False))
    run = _Run(max_steps)
    run.tool_kwargs = tool_kwargs
    for seg_mode, exprs in segments:
        effective = seg_mode or default_mode
        grade_limit = MODES[effective]
        for expr in exprs:
            _precheck(expr, grade_limit)
        for expr in exprs:
            _exec(work, expr, run, baseline_issues)
    hash_before, hash_after = state_hash(doc), state_hash(work)
    return WerdenResult(
        outputs=tuple(run.outputs), proposals=tuple(run.proposals),
        operations=tuple(run.operations), pending=tuple(run.pending),
        hypotheses=dict(run.hypotheses),
        hash_before=hash_before, hash_after=hash_after,
        changed=hash_before != hash_after,
        created_id=run.created_id, value=run.value, document=work,
    )


def apply_tool(doc: ProjectDocument, tool: str, *args, max_steps: int = 1000, **kwargs) -> WerdenResult:
    """Run one registry tool as a mini-transaction and adopt it into ``doc``.

    This is the internal path used by the CLI and the AI-assistant edits:
    same Pre/Post validation as a text program, but arguments are passed
    directly (``None`` means the ``none`` atom: clear the attribute) and
    richer values go through keyword arguments understood by the tool
    (``value=``, ``attrs=``, ``cascade=``, ``parent_id=``, ``power=``,
    ``if_absent=``, …). On ``WerdenError`` ``doc`` is untouched.
    """
    expr = ("act", ("atom", tool), *[("atom", "none" if a is None else str(a)) for a in args])
    result = _run_core(doc, [(None, [expr])], "Executable", max_steps,
                       tool_kwargs=kwargs or None)
    if result.document is not None:
        doc.root = result.document.root
    return result


def apply_program(doc: ProjectDocument, text: str, *, mode: str = "Executable",
                  max_steps: int = 1000) -> WerdenResult:
    """``run_transaction`` plus adopting the staged clone into ``doc``.

    Mirrors ``session.change(staged=True)``: ``doc.root`` is replaced only
    after the whole program succeeded, so a refusal leaves ``doc`` intact.
    """
    result = run_transaction(doc, text, mode=mode, max_steps=max_steps)
    if result.document is not None:
        doc.root = result.document.root
    return result
