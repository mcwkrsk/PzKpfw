"""An open project without any user interface: document, file, history.

Both interfaces (Qt and the classic Tk one) need the same rules for
opening, editing, undoing and saving; the Qt interface uses this class.

    session = ProjectSession()
    session.open(path)
    session.change("Переименовано действие", lambda doc: doc.update_action(...))
    session.undo(); session.redo()
    session.save()

Every change is one undoable step: ``change`` takes a snapshot before and
after the edit (the snapshots are compressed by SnapshotHistory). Listeners
are told about every change so views can refresh.
"""
from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .backups import create_project_backup
from .document import ProjectDocument
from .history import SnapshotHistory
from .i18n import tr


class SessionError(RuntimeError):
    """A message for the user."""


@dataclass(frozen=True)
class ChangeEvent:
    kind: str            # 'open' | 'new' | 'edit' | 'undo' | 'redo' | 'save' | 'close' | 'restore'
    label: str = ""


def _fingerprint(snapshot: bytes | None) -> str | None:
    return hashlib.sha256(snapshot).hexdigest() if snapshot is not None else None


class ProjectSession:
    def __init__(self, *, history_limit: int = 50):
        self.doc: ProjectDocument | None = None
        self.path: Path | None = None
        self.history = SnapshotHistory(limit=history_limit)
        self.revision = 0
        self._snapshot: bytes | None = None
        self._saved: str | None = None
        self._listeners: list[Callable[[ChangeEvent], None]] = []

    # ---- listeners -----------------------------------------------------------------------------
    def subscribe(self, callback: Callable[[ChangeEvent], None]) -> None:
        self._listeners.append(callback)

    def _emit(self, kind: str, label: str = "") -> None:
        self.revision += 1
        event = ChangeEvent(kind, label)
        for callback in list(self._listeners):
            callback(event)

    # ---- state ---------------------------------------------------------------------------------
    def _take_snapshot(self) -> bytes | None:
        if self.doc is None:
            return None
        return ET.tostring(self.doc.root, encoding="utf-8", short_empty_elements=True)

    @property
    def dirty(self) -> bool:
        if self.doc is None:
            return False
        return self._saved is None or _fingerprint(self._snapshot) != self._saved

    @property
    def title(self) -> str:
        if self.doc is None:
            return tr("без проекта")
        return self.path.name if self.path else tr("Новый проект")

    @property
    def can_undo(self) -> bool:
        return self.doc is not None and self.history.can_undo

    @property
    def can_redo(self) -> bool:
        return self.doc is not None and self.history.can_redo

    def _reset(self, doc: ProjectDocument | None, path: Path | None, *, saved: bool) -> None:
        self.doc, self.path = doc, path
        self.history.clear()
        self._snapshot = self._take_snapshot()
        self._saved = _fingerprint(self._snapshot) if saved else None

    # ---- opening -------------------------------------------------------------------------------
    def open(self, path: str | Path) -> list[str]:
        """Open a file; returns the validation notes (the file opens anyway)."""
        path = Path(path)
        doc = ProjectDocument.load(path)
        self._reset(doc, path, saved=True)
        self.history.note("open", "Проект открыт", details=[str(path)], state=self._snapshot)
        self._emit("open", path.name)
        return doc.validate()

    def adopt(self, doc: ProjectDocument, path: Path | None = None, *, saved: bool = False, kind: str = "new",
              label: str = "") -> None:
        """Start working on a document created in memory (new project, recovered copy)."""
        self._reset(doc, path, saved=saved)
        self._emit(kind, label)

    def close(self) -> None:
        self._reset(None, None, saved=True)
        self._emit("close")

    # ---- editing -------------------------------------------------------------------------------
    def change(self, label: str, edit: Callable[[ProjectDocument], object], *, staged: bool = True):
        """Apply edit(doc) as one undoable step.

        With staged=True the edit runs on a copy first, so a failing edit
        leaves the project untouched. Returns what edit returned.
        """
        if self.doc is None:
            raise SessionError(tr("Сначала откройте проект."))
        before = self._snapshot if self._snapshot is not None else self._take_snapshot()
        if staged:
            copy = self.doc.clone()
            result = edit(copy)
            self.doc.root = copy.root
        else:
            result = edit(self.doc)
        after = self._take_snapshot()
        if after == before:
            return result
        self.history.record(before, after, label)
        self._snapshot = after
        self._emit("edit", label)
        return result

    def touched(self, label: str) -> None:
        """Record an edit that was made on self.doc directly."""
        before = self._snapshot
        after = self._take_snapshot()
        if before is None or after == before:
            return
        self.history.record(before, after, label)
        self._snapshot = after
        self._emit("edit", label)

    def _restore(self, snapshot: bytes, kind: str, label: str) -> None:
        restored = ProjectDocument.from_bytes(snapshot)
        restored.source_path = str(self.path) if self.path else None
        self.doc = restored
        self._snapshot = snapshot
        self._emit(kind, label)

    def undo(self) -> str | None:
        if not self.can_undo:
            return None
        result = self.history.undo(self._snapshot or b"")
        if result is None:
            return None
        snapshot, label = result
        self._restore(snapshot, "undo", label)
        return label

    def redo(self) -> str | None:
        if not self.can_redo:
            return None
        result = self.history.redo(self._snapshot or b"")
        if result is None:
            return None
        snapshot, label = result
        self._restore(snapshot, "redo", label)
        return label

    # ---- saving --------------------------------------------------------------------------------
    def save(self, path: str | Path | None = None):
        """Save to path (or the current file). Returns the backup made, if any.

        Raises SessionError with the validation problems when the project
        would not open in IS-2.
        """
        if self.doc is None:
            raise SessionError(tr("Сначала откройте проект."))
        target = Path(path) if path is not None else self.path
        if target is None:
            raise SessionError(tr("Укажите файл для сохранения."))
        issues = self.doc.validate()
        if issues:
            raise SessionError(tr("Сохранение остановлено:\n\n{issues}").format(issues="\n".join(issues[:30])))
        backup = None
        payload = self.doc.to_bytes()
        if target.exists() and target.read_bytes() != payload:
            backup = create_project_backup(target)
        self.doc.save(target)
        self.path = target
        self._snapshot = self._take_snapshot()
        self._saved = _fingerprint(self._snapshot)
        self.history.note("save", "Проект сохранён", details=[str(target)], state=self._snapshot)
        self._emit("save", target.name)
        return backup

    def mark_saved_externally(self, snapshot: bytes) -> bool:
        """After an autosave into the project file: clean if nothing changed meanwhile."""
        if snapshot is not self._snapshot and snapshot != self._snapshot:
            return False
        self._saved = _fingerprint(snapshot)
        self._emit("save", self.path.name if self.path else "")
        return True

    @property
    def snapshot(self) -> bytes | None:
        return self._snapshot
