"""MCP client configurations for the «MCP-управление» panel.

Stdlib only, so tests build the configurations without Qt. An installed copy of
PzKpfw runs on pythonw.exe, which has no stdio; an MCP client needs a console
python to launch the stdio shim, so pythonw.exe becomes python.exe next to it
(when that file exists — otherwise the panel warns).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# modules/mcp/shim.py — the stdio proxy the AI client launches.
SHIM_PATH = Path(__file__).resolve().parents[1] / "shim.py"

# The shim needs -X utf8: on Windows the client's default code page (cp1251/
# cp866) would mangle the Cyrillic arguments of tools/call.
SHIM_ARGS = ["-X", "utf8"]


def _tr(message: str) -> str:
    """tr() when the module runs inside the application, identity otherwise."""
    try:
        from is2_re.i18n import tr
    except ImportError:
        return message
    return tr(message)


def console_python(executable: str | None = None) -> tuple[str, str]:
    """(command, warning): a console Python for MCP client configurations.

    pythonw.exe has no stdio, so it is replaced by python.exe next to it; when
    that file is missing the warning explains what to do."""
    exe = executable or sys.executable or "python"
    if Path(exe).name.lower() == "pythonw.exe":
        candidate = Path(exe).with_name("python.exe")
        if candidate.is_file():
            return str(candidate), ""
        return exe, _tr("Не найден python.exe рядом с pythonw.exe: укажите в конфиге "
                        "консольный Python (python.exe), иначе MCP-клиент не получит "
                        "вывод прокси.")
    return exe, ""


def client_config(key: str, *, executable: str | None = None,
                  shim_path: str | Path | None = None) -> tuple[dict, str]:
    """(config, warning) for one client key.

    claude_desktop / cursor: {"mcpServers": {"pzkpfw": {command, args}}}
    vscode:                  {"servers":    {"pzkpfw": {command, args}}}
    opencode:                {"mcp": {"servers": {"pzkpfw": {type: local, command: [...]}}}}
    """
    shim = Path(shim_path) if shim_path else SHIM_PATH
    command, warning = console_python(executable)
    args = [*SHIM_ARGS, str(shim)]
    entry = {"command": command, "args": args}
    if key == "vscode":
        config = {"servers": {"pzkpfw": entry}}
    elif key == "opencode":
        config = {"mcp": {"servers": {"pzkpfw": {"type": "local", "command": [command, *args]}}}}
    else:  # claude_desktop, cursor
        config = {"mcpServers": {"pzkpfw": entry}}
    return config, warning


def cli_command(executable: str | None = None,
                shim_path: str | Path | None = None) -> str:
    """The «claude mcp add …» line for a terminal.

    The command parts are quoted for the platform shell: Windows user folders
    routinely contain spaces (and Cyrillic), and an unquoted path breaks the
    command."""
    shim = Path(shim_path) if shim_path else SHIM_PATH
    command, _warning = console_python(executable)
    parts = [command, *SHIM_ARGS, str(shim)]
    if os.name == "nt":
        import subprocess
        quoted = subprocess.list2cmdline(parts)
    else:
        import shlex
        quoted = shlex.join(parts)
    return "claude mcp add pzkpfw -- " + quoted
