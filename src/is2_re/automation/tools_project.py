"""Project tools: new/open/save/close, undo/redo, recovery, backups, autosave."""
from __future__ import annotations

from pathlib import Path

from ..backups import create_project_backup, list_project_backups, restore_project_backup
from ..i18n import tr
from ..session import SessionError
from .controller import AutomationError

OPEN_EXTENSIONS = {".is2", ".xml"}


def _require_open_path(c, path) -> Path:
    target = c.validate_output_path(path, extensions=OPEN_EXTENSIONS, must_exist=True)
    return target


def register(c):
    @c.tool("new_project", "Create a new coursework project (новый проект) in memory: the same fields as "
                "the «Новый проект с главным действием» dialog. Dangerous when the current project has "
                "unsaved changes (the application may ask the human).", destructive=True,
            schema={"type": "object", "properties": {
                "name": {"type": "string", "description": "Project name (Название проекта)."},
                "root_title": {"type": "string", "description": "Title of the root action (Главное действие)."},
                "author": {"type": "string", "description": "Author (Автор), optional."},
                "confirm": {"type": "boolean", "description": "Required true when unsaved changes exist."}}})
    def new_project(params):
        window = c.window
        if window.session.dirty and params.get("confirm") is not True:
            raise AutomationError("NEEDS_CONFIRM",
                                  "the current project has unsaved changes; repeat with confirm=true "
                                  "(the application will ask the human to save or discard)")
        if window.session.dirty and not c.confirm(tr("Несохранённые изменения"),
                                                  tr("Создать новый проект? Несохранённые изменения будут потеряны.")):
            raise AutomationError("USER_DECLINED_OR_TIMEOUT", "creating a new project was declined")
        name = str(params.get("name") or tr("Новый проект")).strip()
        root_title = str(params.get("root_title") or tr("Проектировочный расчёт")).strip()
        author = str(params.get("author") or "")
        try:
            window.create_project(name, root_title, author=author)
        except Exception as exc:
            raise AutomationError("PRECONDITION_FAILED", f"the project was not created: {exc}")
        return {"name": name, "root_title": root_title, "author": author, "dirty": True}

    @c.tool("open_project", "Open a .is2/.xml project file (открыть проект). Absolute local path only. "
                "When the current project has unsaved changes: discard_unsaved=false returns NEEDS_CONFIRM, "
                "discard_unsaved=true asks the human (up to 120 s).", destructive=True,
            schema={"type": "object", "properties": {
                "path": {"type": "string", "description": "Absolute path to the .is2/.xml file."},
                "discard_unsaved": {"type": "boolean", "description": "True to proceed despite unsaved changes."},
                "confirm": {"type": "boolean", "description": "Required true together with discard_unsaved."}},
                "required": ["path"]})
    def open_project(params):
        window = c.window
        target = _require_open_path(c, params.get("path"))
        if window.session.dirty:
            if not params.get("discard_unsaved", False):
                raise AutomationError("NEEDS_CONFIRM",
                                      "the current project has unsaved changes; repeat with discard_unsaved=true")
            if params.get("confirm") is not True:
                raise AutomationError("NEEDS_CONFIRM",
                                      "open with loss of unsaved changes needs confirm=true as well")
            if not c.confirm(tr("Несохранённые изменения"),
                             tr("Открыть другой проект? Несохранённые изменения будут потеряны.")):
                raise AutomationError("USER_DECLINED_OR_TIMEOUT", "opening another project was declined")
        try:
            result = window.open_project(target)
        except Exception as exc:
            raise AutomationError("PRECONDITION_FAILED", f"the project was not opened: {exc}")
        return result

    @c.tool("save", "Save the open project to its file (сохранить). Fails when the project was never "
                "saved to a file (use save_as) or when validation stops the save.", idempotent=False,
            schema={"type": "object", "properties": {}})
    def save(params):
        session = c.session()
        if session.doc is None:
            raise AutomationError("NO_PROJECT", "no project is open")
        if session.path is None:
            raise AutomationError("NEEDS_CONFIRM",
                                  "the project has no file yet; use save_as with an absolute path")
        try:
            c.window.save_project()
        except SessionError as exc:
            raise AutomationError("PRECONDITION_FAILED", str(exc))
        except Exception as exc:
            raise AutomationError("INTERNAL", f"the project was not saved: {exc}")
        return {"path": str(session.path), "dirty": session.dirty}

    @c.tool("save_as", "Save the project as (сохранить как) an absolute .is2/.xml path. Overwriting an "
                "existing file needs overwrite=true and the human may be asked to confirm.",
            destructive=True,
            schema={"type": "object", "properties": {
                "path": {"type": "string", "description": "Absolute target path (.is2/.xml)."},
                "overwrite": {"type": "boolean", "description": "True to replace an existing file."},
                "confirm": {"type": "boolean", "description": "Required true when overwriting."}},
                "required": ["path"]})
    def save_as(params):
        window = c.window
        if window.session.doc is None:
            raise AutomationError("NO_PROJECT", "no project is open")
        target = c.validate_output_path(params.get("path"), extensions=OPEN_EXTENSIONS)
        overwrite = bool(params.get("overwrite", False))
        if target.exists() and not overwrite:
            raise AutomationError("NEEDS_CONFIRM", f"{target} already exists; repeat with overwrite=true")
        if target.exists() and params.get("confirm") is not True:
            raise AutomationError("NEEDS_CONFIRM", "overwriting a file needs confirm=true")
        if target.exists() and not c.confirm(tr("Перезапись файла"),
                                             tr("Файл {path} уже существует. Перезаписать его?").format(path=target)):
            raise AutomationError("USER_DECLINED_OR_TIMEOUT", "overwriting the file was declined")
        try:
            window.save_project(target)
        except SessionError as exc:
            raise AutomationError("PRECONDITION_FAILED", str(exc))
        except Exception as exc:
            raise AutomationError("INTERNAL", f"the project was not saved: {exc}")
        return {"path": str(target), "dirty": c.session().dirty}

    @c.tool("close_project", "Close the open project (закрыть проект) without quitting. Dangerous when "
                "there are unsaved changes (the application may ask the human).", destructive=True,
            schema={"type": "object", "properties": {
                "confirm": {"type": "boolean", "description": "Required true when unsaved changes exist."}}})
    def close_project(params):
        window = c.window
        if window.session.dirty and params.get("confirm") is not True:
            raise AutomationError("NEEDS_CONFIRM",
                                  "the project has unsaved changes; repeat with confirm=true")
        if window.session.dirty and not c.confirm(tr("Несохранённые изменения"),
                                                  tr("Закрыть проект? Несохранённые изменения будут потеряны.")):
            raise AutomationError("USER_DECLINED_OR_TIMEOUT", "closing the project was declined")
        window.session.close()
        return {"closed": True}

    @c.tool("undo", "Undo the last edit (отменить, Ctrl+Z). One MCP edit is exactly one undo step.",
            idempotent=False, schema={"type": "object", "properties": {}})
    def undo(params):
        label_text = c.session().undo()
        if label_text is None:
            raise AutomationError("PRECONDITION_FAILED", "nothing to undo")
        c.window.show_status(tr("Отменено") + ": " + label_text)
        return {"undone": label_text}

    @c.tool("redo", "Redo the last undone edit (повторить, Ctrl+Y).", idempotent=False,
            schema={"type": "object", "properties": {}})
    def redo(params):
        label_text = c.session().redo()
        if label_text is None:
            raise AutomationError("PRECONDITION_FAILED", "nothing to redo")
        c.window.show_status(tr("Повторено") + ": " + label_text)
        return {"redone": label_text}

    @c.tool("restore_recovery", "Restore unsaved work (восстановить несохранённую работу) left by a previous "
                "run. index selects the recovery copy (0-based, default: the newest). Dangerous: the current "
                "project is replaced (the application may ask the human).", destructive=True,
            schema={"type": "object", "properties": {
                "index": {"type": "integer", "description": "Which recovery copy (default: newest)."},
                "confirm": {"type": "boolean", "description": "Required true."}}})
    def restore_recovery(params):
        if params.get("confirm") is not True:
            raise AutomationError("NEEDS_CONFIRM", "restore_recovery replaces the open project; "
                                                   "repeat with confirm=true")
        window = c.window
        orphans = window.recovery_orphans()
        if not orphans:
            raise AutomationError("NOT_FOUND", "there is no unsaved work to restore")
        index = params.get("index")
        if index is None:
            item = max(orphans, key=lambda r: r.saved_at)
        else:
            try:
                idx = int(index)
            except (TypeError, ValueError):
                raise AutomationError("BAD_REQUEST", f"index must be an integer, got {index!r}")
            if not 0 <= idx < len(orphans):
                raise AutomationError("BAD_REQUEST", f"index {idx} out of range ({len(orphans)} recovery copies)")
            item = orphans[idx]
        if window.session.dirty and not c.confirm(tr("Восстановление"),
                                                  tr("Открыть восстановленную копию? Несохранённые изменения "
                                                     "текущего проекта будут потеряны.")):
            raise AutomationError("USER_DECLINED_OR_TIMEOUT", "restoring was declined")
        title = window.adopt_recovery(item)
        return {"restored": title, "source": item.source}

    @c.tool("set_autosave_to_file", "Turn autosave into the project file on/off (автосохранение в файл "
                "проекта). Idempotent.", idempotent=True,
            schema={"type": "object", "properties": {
                "enabled": {"type": "boolean", "description": "True to save into the project file."}}})
    def set_autosave_to_file(params):
        from .. import autosave as pz_autosave
        enabled = bool(params.get("enabled", False))
        c.window.autosave_to_file = enabled
        pz_autosave.save_settings(to_file=enabled)
        return {"autosave_to_file": enabled}

    @c.tool("create_backup", "Create a backup copy (резервная копия) of the project file now. Needs the "
                "project to be saved to a file.", idempotent=False,
            schema={"type": "object", "properties": {}})
    def create_backup(params):
        path = c.session().path
        if path is None or not path.exists():
            raise AutomationError("PRECONDITION_FAILED", "save the project to a file first")
        record = create_project_backup(path)
        return {"path": str(record.path), "created_at": record.created_at, "size_bytes": record.size_bytes}

    @c.tool("restore_backup", "Restore the project file from a backup (восстановить из резервной копии) "
                "and reopen it. Dangerous: unsaved changes are lost (the application asks the human). "
                "index selects the backup (0-based, default: the newest).", destructive=True,
            schema={"type": "object", "properties": {
                "index": {"type": "integer", "description": "Which backup (default: newest)."},
                "confirm": {"type": "boolean", "description": "Required true."}}})
    def restore_backup(params):
        if params.get("confirm") is not True:
            raise AutomationError("NEEDS_CONFIRM", "restore_backup replaces the project file; "
                                                   "repeat with confirm=true")
        session = c.session()
        if session.path is None or not session.path.exists():
            raise AutomationError("PRECONDITION_FAILED", "save the project to a file first")
        records = list_project_backups(session.path)
        if not records:
            raise AutomationError("NOT_FOUND", "there are no backups of this project")
        index = params.get("index")
        if index is None:
            record = records[0]
        else:
            try:
                idx = int(index)
            except (TypeError, ValueError):
                raise AutomationError("BAD_REQUEST", f"index must be an integer, got {index!r}")
            if not 0 <= idx < len(records):
                raise AutomationError("BAD_REQUEST", f"index {idx} out of range ({len(records)} backups)")
            record = records[idx]
        # Restoring always replaces the project file, so the human confirms every time
        # (not only when there are unsaved changes).
        if not c.confirm(tr("Резервные копии"),
                         tr("Заменить файл проекта выбранной копией? Несохранённые "
                            "изменения будут потеряны.")):
            raise AutomationError("USER_DECLINED_OR_TIMEOUT", "restoring the backup was declined")
        try:
            restore_project_backup(record.path, session.path, overwrite=True)
            session.open(session.path)
        except Exception as exc:
            raise AutomationError("INTERNAL", f"the backup was not restored: {exc}")
        c.window.show_status(tr("Проект восстановлен из резервной копии"))
        return {"restored_from": str(record.path), "created_at": record.created_at}