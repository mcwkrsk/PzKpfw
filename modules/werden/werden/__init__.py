"""PzKpfw module «WERDEN» (id werden, since 1.4.1).

A small WERDEN interpreter panel over the open project: the core bridge
``is2_re.werden`` does the work (modes as grades, transactional ``act``
tools over ``ProjectDocument``); this module only adds the panel, the
menu commands and the preview/apply plumbing through the module API.

- Expressive and Cognitive programs never touch the document: outputs and
  hypothesis proposals are reported in the panel log;
- Executable programs run first on a clone; the resulting operations are
  offered through ``api.preview_change`` and land as one undoable edit
  only after the user agrees -- the WERDEN ``act`` Post-check plus the
  editor's own history.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from is2_re.werden import WerdenError, project_state, run_transaction

__all__ = ["register", "run_program", "format_result", "snapshot_lines", "DEMO_PROGRAMS", "MODES"]

MODES = ("Expressive", "Cognitive", "Executable")

DEMO_PROGRAMS = {
    "Expressive": "obs(composition);\nask(nodes);\ncount(select(kind:action))",
    "Cognitive": "hyp(assert(proposal1:ACTION, manual));\n"
                 "split_ctx(spd);\n"
                 "ask(hypotheses);\n"
                 "retract_hyp(proposal1)",
    "Executable": 'act(rename_action, <id>, "Новое имя")',
}


def snapshot_lines(doc) -> list[str]:
    state = project_state(doc)
    counts = state["counts"]
    lines = [
        f"Состояние проекта (Σ): hash {state['hash'][:16]}",
        f"Действий: {counts['actions']}; параметров: {counts['parameters']}; "
        f"объектов: {counts['objects']}; связей: {counts['edges']}",
    ]
    issues = state["issues"]
    lines.append(f"Предупреждений валидации: {len(issues)}")
    lines.extend(f"  ! {issue}" for issue in issues[:10])
    return lines


def format_result(result, mode: str) -> list[str]:
    lines = [
        f"Режим: {mode}",
        f"hash: {result.hash_before[:16]} -> {result.hash_after[:16]}"
        + (" (изменён)" if result.changed else " (без изменений)"),
    ]
    if result.outputs:
        lines.append("Вывод:")
        lines.extend(f"  {line}" for line in result.outputs)
    if result.proposals:
        lines.append("Гипотезы и предложения (в проект не записаны):")
        lines.extend(f"  {line}" for line in result.proposals)
    if result.operations:
        lines.append("Акты:")
        lines.extend(f"  {line}" for line in result.operations)
    return lines


def run_program(api, text: str, mode: str, log) -> None:
    """Run one panel program; ``log`` receives one text block."""
    doc = api.document()
    if doc is None:
        log("Сначала откройте проект .is2.")
        return
    try:
        if mode == "Executable":
            staged = run_transaction(doc, text, mode=mode)
            summary = list(staged.operations) or ["(состояние не меняется)"]
            summary.extend(staged.outputs)

            def change(target):
                result = run_transaction(target, text, mode=mode)
                target.root = result.document.root

            applied = api.preview_change("WERDEN: выполнение программы", summary, change)
            log("\n".join(format_result(staged, mode))
                + f"\n{'Применено одной отменяемой правкой.' if applied else 'Не применено: предпросмотр отменён.'}")
        else:
            result = run_transaction(doc, text, mode=mode)
            log("\n".join(format_result(result, mode)))
    except WerdenError as exc:
        log(f"Отказ WERDEN ({exc.code}): {exc}")
    except Exception as exc:  # the panel must report, not crash the editor
        log(f"Ошибка: {type(exc).__name__}: {exc}")


class WerdenPanel:
    """Classic (Tk) panel; the Qt twin lives in qt_panel.py."""

    handle = None

    def __init__(self, api, frame):
        self.api = api
        hint = ttk.Label(
            frame,
            text="Expressive и Cognitive не меняют проект. Executable выполняется "
                 "только через предпросмотр и отменяется Ctrl+Z.",
            style="Muted.TLabel", wraplength=340, justify="left")
        hint.pack(fill="x", pady=(0, 6))
        top = ttk.Frame(frame)
        top.pack(fill="x", pady=(0, 6))
        ttk.Label(top, text="Режим:").pack(side="left")
        self.mode_var = tk.StringVar(value="Expressive")
        self.mode_box = ttk.Combobox(top, textvariable=self.mode_var, values=MODES,
                                     state="readonly", width=14)
        self.mode_box.pack(side="left", padx=(4, 8))
        self.mode_box.bind("<<ComboboxSelected>>", lambda _e: self._set_demo())
        ttk.Button(top, text="Выполнить", style="Primary.TButton", command=self.run).pack(side="left")
        ttk.Button(top, text="Снимок Σ", command=self.snapshot).pack(side="left", padx=(8, 0))
        self.program = tk.Text(frame, height=7, wrap="word", undo=False)
        self.program.pack(fill="x", pady=(0, 6))
        self._set_demo()
        self.log_box = tk.Text(frame, height=14, wrap="word", state="disabled")
        self.log_box.pack(fill="both", expand=True)
        doc = self.api.document()
        if doc is not None:
            self._log("\n".join(snapshot_lines(doc)))

    def _set_demo(self):
        self.program.delete("1.0", "end")
        self.program.insert("1.0", DEMO_PROGRAMS[self.mode_var.get()])

    def _log(self, text: str):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.insert("1.0", text)
        self.log_box.configure(state="disabled")

    def snapshot(self):
        doc = self.api.document()
        self._log("\n".join(snapshot_lines(doc)) if doc is not None else "Сначала откройте проект .is2.")

    def run(self):
        selected = self.api.selected_action() if self.mode_var.get() == "Executable" else None
        text = self.program.get("1.0", "end").strip()
        if selected and "<id>" in text:
            text = text.replace("<id>", str(selected))
        run_program(self.api, text, self.mode_var.get(), self._log)


def register(api):
    def show_snapshot():
        doc = api.document()
        if doc is None:
            api.show_text("WERDEN: снимок состояния", "Сначала откройте проект .is2.")
            return
        api.show_text("WERDEN: снимок состояния", "\n".join(snapshot_lines(doc)))

    api.add_menu_command("WERDEN: снимок состояния", show_snapshot)
    if getattr(api, "toolkit", "tk") == "qt":
        from .qt_panel import register_qt
        return register_qt(api)
    holder: dict = {}

    def build(frame):
        holder["panel"] = WerdenPanel(api, frame)

    handle = api.add_side_panel("WERDEN", build, button="WERDEN",
                                tooltip="WERDEN: интерпретатор поверх открытого проекта .is2")
    panel = holder.get("panel")
    if panel is None:
        return
    panel.handle = handle

    def show_panel():
        handle.show()

    api.add_menu_command("WERDEN: панель интерпретатора", show_panel)
