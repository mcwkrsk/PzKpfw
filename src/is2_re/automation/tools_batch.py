"""Batch tools: the WERDEN bridge (registry tools and text programs).

WERDEN is the transactional edit language of the project: every tool has Pre/Post
checks, a whole program is one transaction on a clone, and a refusal leaves the
document untouched. Here each call becomes exactly one ``session.change`` step
(«MCP: WERDEN: …»), so one Ctrl+Z undoes one MCP batch call.
"""
from __future__ import annotations

from ..werden import WERDEN_TOOLS, WerdenError, apply_program, apply_tool
from .controller import AutomationError


def _run_one(doc, tool, args, kwargs):
    """One registry tool inside the caller's session.change edit function."""
    if tool not in WERDEN_TOOLS:
        raise AutomationError("NOT_FOUND", f"unknown WERDEN tool {tool!r}; known: {sorted(WERDEN_TOOLS)}")
    try:
        return apply_tool(doc, tool, *args, max_steps=1000, **kwargs)
    except WerdenError as exc:
        raise AutomationError("PRECONDITION_FAILED", f"WERDEN refused {tool}: {exc}")


def register(c):
    @c.tool("run_werden_tool", "Run one WERDEN registry tool on the open project: add_action, add_child, "
                "rename_action, set_action, delete_action (cascade), reorder, add_parameter, "
                "update_parameter, set_parameter_object, add_object, delete_object, delete_parameter, "
                "add_matrix_link, remove_matrix_link, drop_matrix_links, set_matrix_link_power, "
                "add_alternative_argument, set_alternative_labels. Pre/Post checks guard every step; "
                "a refusal changes nothing. One undo step.",
            schema={"type": "object", "properties": {
                "tool": {"type": "string", "description": "Registry tool name."},
                "args": {"type": "array", "items": {}, "description": "Positional arguments (None = the "
                                                                      "«none» atom)."},
                "kwargs": {"type": "object", "description": "Keyword arguments (value=, cascade=, "
                                                                   "if_absent=…)."}},
                "required": ["tool"]})
    def run_werden_tool(params):
        tool = str(params.get("tool") or "").strip()
        args = list(params.get("args") or [])
        kwargs = dict(params.get("kwargs") or {})
        if tool not in WERDEN_TOOLS:
            raise AutomationError("NOT_FOUND", f"unknown WERDEN tool {tool!r}; known: {sorted(WERDEN_TOOLS)}")

        def edit(doc):
            return _run_one(doc, tool, args, kwargs)

        result = c.session().change(c.edit_label(f"WERDEN: {tool}"), edit)
        return {"tool": tool, "changed": bool(getattr(result, "changed", False)),
                "created_id": getattr(result, "created_id", None),
                "value": getattr(result, "value", None),
                "operations": list(getattr(result, "operations", ()))[:20]}

    @c.tool("run_werden_program", "Run a WERDEN text program (несколько операций одной транзакцией): "
                "mode Expressive reads only, Cognitive records hypotheses without writing, Executable "
                "acts. The whole program is one undo step; a refusal changes nothing.",
            schema={"type": "object", "properties": {
                "program": {"type": "string", "description": "WERDEN program text."},
                "mode": {"type": "string", "enum": ["Expressive", "Cognitive", "Executable"],
                         "description": "Default: Executable."}},
                "required": ["program"]})
    def run_werden_program(params):
        text = str(params.get("program") or "")
        if not text.strip():
            raise AutomationError("BAD_REQUEST", "program is required")
        mode = str(params.get("mode") or "Executable")
        if mode not in ("Expressive", "Cognitive", "Executable"):
            raise AutomationError("BAD_REQUEST", f"mode must be Expressive, Cognitive or Executable, got {mode!r}")

        def edit(doc):
            return apply_program(doc, text, mode=mode, max_steps=1000)

        try:
            result = c.session().change(c.edit_label(f"WERDEN: {mode} program"), edit)
        except WerdenError as exc:
            raise AutomationError("PRECONDITION_FAILED", f"WERDEN refused the program: {exc}")
        return {"mode": mode, "changed": bool(getattr(result, "changed", False)),
                "outputs": list(getattr(result, "outputs", ()))[:20],
                "proposals": list(getattr(result, "proposals", ()))[:20],
                "operations": list(getattr(result, "operations", ()))[:20]}

    @c.tool("batch_edits", "Run several WERDEN registry tools as ONE undoable step (один шаг отмены): "
                "a list of {tool, args, kwargs}. All of them or none: the first refusal aborts the "
                "whole batch.", schema={"type": "object", "properties": {
                "edits": {"type": "array", "items": {"type": "object"},
                          "description": "[{tool, args?, kwargs?}, …] in order."}},
                "required": ["edits"]})
    def batch_edits(params):
        edits = params.get("edits")
        if not isinstance(edits, list) or not edits:
            raise AutomationError("BAD_REQUEST", "edits must be a non-empty list of {tool, args, kwargs}")
        for i, item in enumerate(edits):
            if not isinstance(item, dict) or not item.get("tool"):
                raise AutomationError("BAD_REQUEST", f"edits[{i}] must be an object with a tool name")

        def edit(doc):
            outputs = []
            for item in edits:
                outputs.append(_run_one(doc, str(item["tool"]), list(item.get("args") or []),
                                        dict(item.get("kwargs") or {})))
            return outputs

        try:
            results = c.session().change(c.edit_label(f"WERDEN: batch ({len(edits)})"), edit)
        except WerdenError as exc:
            raise AutomationError("PRECONDITION_FAILED", f"WERDEN refused the batch: {exc}")
        return {"count": len(results),
                "results": [{"tool": str(item["tool"]),
                             "changed": bool(getattr(r, "changed", False)),
                             "created_id": getattr(r, "created_id", None)}
                            for item, r in zip(edits, results)]}
