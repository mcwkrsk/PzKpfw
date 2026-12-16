"""Export tools: SVG schemes, HTML/CSV exports, the project kit and the DOCX report.

Every export writes only to absolute paths with a whitelisted extension; replacing
an existing file needs overwrite=true (and the human may confirm). Long exports
use the 120 s timeout of the controller.
"""
from __future__ import annotations

import sys
from pathlib import Path

from ..i18n import tr
from .controller import AutomationError

EXPORT_TIMEOUT = 120.0


def _import_is2_check():
    """The «Помощник по курсовой» (is2_check) module, imported without dialogs.

    Returns the module or None when it is not installed/enabled."""
    from .. import modules as pz_modules
    for module in pz_modules.installed_modules():
        if module.manifest.id != "is2_check" or not module.enabled:
            continue
        folder = str(module.path)
        deps = str(module.path / "deps")
        for entry in (folder, deps):
            if entry not in sys.path:
                sys.path.insert(0, entry)
        try:
            import is2_check.report as report
            return report
        except ImportError:
            return None
    return None


def register(c):
    @c.tool("export_spd_svg", "Export the SPD scheme (схема СПД) of the current sheet as SVG. The path "
                "must be absolute with a .svg extension; overwriting needs overwrite=true.",
            timeout=EXPORT_TIMEOUT,
            schema={"type": "object", "properties": {
                "path": {"type": "string", "description": "Absolute target .svg path."},
                "overwrite": {"type": "boolean", "description": "True to replace an existing file."}},
                "required": ["path"]})
    def export_spd_svg(params):
        c.doc()
        target = c.validate_output_path(params.get("path"), must_exist=False,
                                        overwrite=bool(params.get("overwrite", False)))
        if target.exists() and not params.get("overwrite", False):
            raise AutomationError("NEEDS_CONFIRM", f"{target} already exists; repeat with overwrite=true")
        if target.exists():
            c.confirm_overwrite(target, tr("схему СПД"))
        try:
            c.window.export_spd_svg_to(target)
        except (OSError, ValueError) as exc:
            raise AutomationError("INTERNAL", f"the scheme was not exported: {exc}")
        return {"path": str(target)}

    @c.tool("export_decomposition_svg", "Export one decomposition diagram (диаграмма декомпозиции) as SVG. "
                "sheet: a sheet-head code (z11) or empty for the full diagram (Полная диаграмма).",
            timeout=EXPORT_TIMEOUT,
            schema={"type": "object", "properties": {
                "path": {"type": "string", "description": "Absolute target .svg path."},
                "sheet": {"type": "string", "description": "Sheet code or empty for the full diagram."},
                "overwrite": {"type": "boolean"}},
                "required": ["path"]})
    def export_decomposition_svg(params):
        from ..decomposition_view import diagram_svg
        from . import vocab
        doc = c.doc()
        target = c.validate_output_path(params.get("path"), overwrite=bool(params.get("overwrite", False)))
        if target.exists():
            if not params.get("overwrite", False):
                raise AutomationError("NEEDS_CONFIRM", f"{target} already exists; repeat with overwrite=true")
            c.confirm_overwrite(target, tr("диаграмму декомпозиции"))
        page = c.page("decomposition")
        sheet = str(params.get("sheet") or "").strip()
        focus = None
        if sheet:
            focus = vocab.action_id(doc, sheet)
            if focus is None:
                raise AutomationError("NOT_FOUND", f"sheet {sheet!r} not found")
        try:
            target.write_text(diagram_svg(doc, focus, show_codes=page.codes.isChecked(),
                                          show_symbols=page.symbols.isChecked()), encoding="utf-8")
        except OSError as exc:
            raise AutomationError("INTERNAL", f"the diagram was not exported: {exc}")
        return {"path": str(target), "sheet": sheet or None}

    @c.tool("export_decomposition_all", "Export every decomposition sheet (все листы декомпозиции) into a "
                "folder: the full diagram plus one SVG per sheet head. overwriting needs overwrite=true.",
            timeout=EXPORT_TIMEOUT,
            schema={"type": "object", "properties": {
                "folder": {"type": "string", "description": "Absolute target folder."},
                "overwrite": {"type": "boolean"}},
                "required": ["folder"]})
    def export_decomposition_all(params):
        c.doc()
        folder = c.validate_output_path(params.get("folder"), directory=True, must_exist=True)
        page = c.page("decomposition")
        targets = page._export_targets(folder)
        if any(p.exists() for p, _ in targets):
            if not params.get("overwrite", False):
                raise AutomationError("NEEDS_CONFIRM",
                                      "some SVG files already exist; repeat with overwrite=true")
            if not c.confirm(tr("Экспорт"), tr("Некоторые SVG-файлы уже существуют. Перезаписать?")):
                raise AutomationError("USER_DECLINED_OR_TIMEOUT", "overwriting was declined")
        try:
            count = page.export_all_svg(folder)
        except (OSError, ValueError) as exc:
            raise AutomationError("INTERNAL", f"the sheets were not exported: {exc}")
        return {"folder": str(folder), "files": count}

    @c.tool("export_specifications_html", "Export the specification forms (формы спецификаций) as one HTML "
                "page. Absolute path with a .html extension.", timeout=EXPORT_TIMEOUT,
            schema={"type": "object", "properties": {
                "path": {"type": "string"}, "overwrite": {"type": "boolean"}},
                "required": ["path"]})
    def export_specifications_html(params):
        c.doc()
        target = c.validate_output_path(params.get("path"), extensions={".html"},
                                        overwrite=bool(params.get("overwrite", False)))
        if target.exists():
            if not params.get("overwrite", False):
                raise AutomationError("NEEDS_CONFIRM", f"{target} already exists; repeat with overwrite=true")
            c.confirm_overwrite(target, tr("формы спецификаций"))
        try:
            c.page("specs").export_html(target)
        except (OSError, ValueError) as exc:
            raise AutomationError("INTERNAL", f"the forms were not exported: {exc}")
        return {"path": str(target)}

    @c.tool("export_matrix_csv", "Export the primary matrix (матрица) as CSV. Absolute path with a .csv "
                "extension.", timeout=EXPORT_TIMEOUT,
            schema={"type": "object", "properties": {
                "path": {"type": "string"}, "overwrite": {"type": "boolean"}},
                "required": ["path"]})
    def export_matrix_csv(params):
        from ..exports import write_export
        c.doc()
        target = c.validate_output_path(params.get("path"), extensions={".csv"},
                                        overwrite=bool(params.get("overwrite", False)))
        if target.exists():
            if not params.get("overwrite", False):
                raise AutomationError("NEEDS_CONFIRM", f"{target} already exists; repeat with overwrite=true")
            c.confirm_overwrite(target, tr("матрицу"))
        try:
            write_export(c.doc(), target, "primary-matrix", source_path=c.session().path,
                         overwrite=True)
        except (OSError, ValueError) as exc:
            raise AutomationError("INTERNAL", f"the matrix was not exported: {exc}")
        return {"path": str(target)}

    @c.tool("export_report_html", "Export the project report (отчёт по проекту) as HTML. Absolute path "
                "with a .html extension.", timeout=EXPORT_TIMEOUT,
            schema={"type": "object", "properties": {
                "path": {"type": "string"}, "overwrite": {"type": "boolean"}},
                "required": ["path"]})
    def export_report_html(params):
        from ..exports import write_export
        c.doc()
        target = c.validate_output_path(params.get("path"), extensions={".html"},
                                        overwrite=bool(params.get("overwrite", False)))
        if target.exists():
            if not params.get("overwrite", False):
                raise AutomationError("NEEDS_CONFIRM", f"{target} already exists; repeat with overwrite=true")
            c.confirm_overwrite(target, tr("отчёт"))
        try:
            write_export(c.doc(), target, "report", source_path=c.session().path, overwrite=True)
        except (OSError, ValueError) as exc:
            raise AutomationError("INTERNAL", f"the report was not exported: {exc}")
        return {"path": str(target)}

    @c.tool("export_project_kit", "Export the whole project kit (комплект проекта) into a folder: SPD "
                "scheme, decomposition scheme, forms HTML, report HTML and the check JSON.",
            timeout=EXPORT_TIMEOUT,
            schema={"type": "object", "properties": {
                "folder": {"type": "string", "description": "Absolute target folder."},
                "overwrite": {"type": "boolean"}},
                "required": ["folder"]})
    def export_project_kit(params):
        c.doc()
        folder = c.validate_output_path(params.get("folder"), directory=True, must_exist=True)
        window = c.window
        destinations = window._kit_targets(folder)
        if any(p.exists() for p in destinations):
            if not params.get("overwrite", False):
                raise AutomationError("NEEDS_CONFIRM",
                                      "some kit files already exist; repeat with overwrite=true")
            if not c.confirm(tr("Экспорт"), tr("Некоторые файлы существуют. Перезаписать?")):
                raise AutomationError("USER_DECLINED_OR_TIMEOUT", "overwriting was declined")
        try:
            files = window.export_kit_to(folder)
        except (OSError, ValueError) as exc:
            raise AutomationError("INTERNAL", f"the kit was not exported: {exc}")
        return {"folder": str(folder), "files": files}

    @c.tool("export_docx", "Export the coursework report (отчёт по курсовой в DOCX) with the «Помощник "
                "по курсовой» module (is2_check). Needs the module installed and enabled. Absolute path "
                "with a .docx extension; overwriting needs overwrite=true.", timeout=EXPORT_TIMEOUT,
            schema={"type": "object", "properties": {
                "path": {"type": "string", "description": "Absolute target .docx path; empty = next to "
                                                           "the project file."},
                "author": {"type": "string"}, "group": {"type": "string"}, "topic": {"type": "string"},
                "source": {"type": "string", "description": "The textbook for form C."},
                "overwrite": {"type": "boolean"}},
                "required": []})
    def export_docx(params):
        report = _import_is2_check()
        if report is None:
            raise AutomationError("PRECONDITION_FAILED",
                                  "the «Помощник по курсовой» module (is2_check) is not installed or "
                                  "enabled; install it in «Управление модулями» first")
        doc = c.doc()
        session = c.session()
        raw = str(params.get("path") or "").strip()
        if raw:
            target = c.validate_output_path(raw, extensions={".docx"},
                                            overwrite=bool(params.get("overwrite", False)))
        else:
            base = session.path
            if base is None:
                raise AutomationError("PRECONDITION_FAILED",
                                      "save the project to a file first, or pass an absolute .docx path")
            target = base.with_name(base.stem + " - Отчёт.docx")
        if target.exists():
            if not params.get("overwrite", False):
                raise AutomationError("NEEDS_CONFIRM", f"{target} already exists; repeat with overwrite=true")
            c.confirm_overwrite(target, tr("отчёт в DOCX"))
        try:
            from is2_check.report import ReportOptions
            options = ReportOptions(author=str(params.get("author") or "").strip(),
                                    group=str(params.get("group") or "").strip(),
                                    topic=str(params.get("topic") or "").strip(),
                                    source=str(params.get("source") or "").strip())
            report.write_docx_report(doc.clone(), target, options, source_path=session.path)
        except AutomationError:
            raise
        except Exception as exc:
            raise AutomationError("INTERNAL", f"the DOCX report was not written: {exc}")
        return {"path": str(target)}
