"""Start PzKpfw: the Qt interface, or the classic Tk one.

    python -m is2_re.app [project.is2]            # Qt (offers to install PySide6 if it is missing)
    python -m is2_re.app --classic [project.is2]  # classic Tk interface
"""
from __future__ import annotations

import subprocess
import sys
import threading

QT_REQUIREMENT = "PySide6-Essentials>=6.8,<7"
_qt_error: str = ""


def qt_available() -> bool:
    global _qt_error
    try:
        import PySide6.QtWidgets  # noqa: F401
    except Exception as exc:  # ImportError, or a broken DLL on Windows
        _qt_error = f"{type(exc).__name__}: {exc}"
        return False
    return True


def _pip_install(log) -> bool:
    command = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", QT_REQUIREMENT]
    if sys.prefix == getattr(sys, "base_prefix", sys.prefix):   # not a venv: install for this user only
        command.insert(4, "--user")
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding="utf-8", errors="replace",
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        log(str(exc))
        return False
    for line in process.stdout:
        log(line.rstrip())
    return process.wait() == 0


def offer_qt_install() -> bool:
    """Tell the user that the smooth interface needs Qt and offer to install it.

    Returns True when PySide6 was installed and the Qt interface can start."""
    try:
        import tkinter as tk
        from tkinter import messagebox
    except Exception:
        return False
    from .i18n import tr
    root = tk.Tk()
    root.withdraw()
    try:
        answer = messagebox.askyesno(
            "PzKpfw",
            tr("Не найдена библиотека Qt (PySide6), поэтому открывается классический интерфейс: "
               "в нём масштаб и изменение размера окна работают рывками.\n\n"
               "Установить Qt сейчас? Это около 80 МБ, нужен интернет, один раз.\n\n"
               "Причина: {error}").format(error=_qt_error or "—"),
            parent=root)
        if not answer:
            return False
        window = tk.Toplevel(root)
        window.title("PzKpfw")
        tk.Label(window, text=tr("Устанавливаю Qt (PySide6)…"), padx=16, pady=10).pack(anchor="w")
        text = tk.Text(window, width=90, height=14)
        text.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        lines: list[str] = []
        result: dict[str, bool] = {}
        worker = threading.Thread(target=lambda: result.setdefault("ok", _pip_install(lines.append)), daemon=True)
        worker.start()

        def poll():
            while lines:
                text.insert("end", lines.pop(0) + "\n")
                text.see("end")
            if worker.is_alive():
                window.after(100, poll)
            else:
                window.quit()
        window.after(100, poll)
        root.mainloop()
        window.destroy()
        if result.get("ok"):
            import importlib
            import site
            importlib.invalidate_caches()
            user_site = site.getusersitepackages()
            if user_site not in sys.path:
                sys.path.append(user_site)
            if qt_available():
                return True
        messagebox.showerror(
            "PzKpfw",
            tr("Не удалось установить Qt. Выполните вручную:\n{command}\n\nСейчас откроется классический интерфейс.")
            .format(command=f'"{sys.executable}" -m pip install "{QT_REQUIREMENT}"'),
            parent=root)
        return False
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    classic = "--classic" in argv
    argv = [a for a in argv if a != "--classic"]
    if not classic and (qt_available() or offer_qt_install()):
        from .qtui import main as run_qt
        return run_qt(argv)
    from .gui import main as run_tk
    return run_tk(argv)


if __name__ == "__main__":
    raise SystemExit(main())
