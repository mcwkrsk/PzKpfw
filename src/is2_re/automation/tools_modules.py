"""Module tools: read-only information only.

Installing, uninstalling and enabling modules stays a human action («Управление
модулями»); the MCP layer never touches it.
"""
from __future__ import annotations


def _mcp_shim_path():
    """The stdio proxy of the «mcp» module: the installed modules folder first
    (the installed copy keeps modules in the per-user data dir), then the
    sources checkout next to the application."""
    from pathlib import Path
    try:
        from ..modules import modules_dir
        candidate = modules_dir() / "mcp" / "shim.py"
        if candidate.is_file():
            return candidate
    except OSError:
        pass
    return Path(__file__).resolve().parents[3] / "modules" / "mcp" / "shim.py"


def _console_python() -> str:
    """A console Python for MCP client configs: pythonw.exe has no stdio, so an
    installed copy's launcher becomes python.exe next to it when present."""
    import sys
    from pathlib import Path
    executable = sys.executable or "python"
    if Path(executable).name.lower() == "pythonw.exe":
        candidate = Path(executable).with_name("python.exe")
        if candidate.is_file():
            return str(candidate)
    return executable


def mcp_client_config() -> dict:
    """The same configuration the MCP panel copies: Claude Desktop, Cursor,
    VS Code, OpenCode plus the «claude mcp add» command."""
    import json
    import os
    proxy = _mcp_shim_path()
    command = _console_python()
    args = ["-X", "utf8", str(proxy)]
    entry = {"command": command, "args": args}
    parts = [command, *args]
    # Quoted for the platform shell: paths with spaces (Windows user folders)
    # or Cyrillic would otherwise break the «claude mcp add» command.
    if os.name == "nt":
        import subprocess
        quoted = subprocess.list2cmdline(parts)
    else:
        import shlex
        quoted = shlex.join(parts)
    return {
        "claude_desktop": {"mcpServers": {"pzkpfw": entry}},
        "cursor": {"mcpServers": {"pzkpfw": entry}},
        "vscode": {"servers": {"pzkpfw": entry}},
        "opencode": {"mcp": {"servers": {"pzkpfw": {"type": "local", "command": [command, *args]}}}},
        "claude_cli": "claude mcp add pzkpfw -- " + quoted,
        "json": json.dumps({"mcpServers": {"pzkpfw": entry}}, ensure_ascii=False, indent=2),
    }


def register(c):
    @c.tool("list_modules", "Installed modules (модули): id, name, version, enabled, loaded, menu "
                "commands. Read-only; MCP cannot install, uninstall or enable modules.",
            read_only=True, idempotent=True, schema={"type": "object", "properties": {}})
    def list_modules(params):
        from .. import modules as pz_modules
        return [{"id": m.manifest.id, "name": m.manifest.name, "version": m.manifest.version,
                 "enabled": m.enabled, "loaded": m.loaded, "error": m.error or None}
                for m in pz_modules.installed_modules()]

    @c.tool("get_mcp_config", "The MCP client configuration (конфигурация MCP) for Claude Desktop, "
                "Cursor, VS Code and OpenCode plus the «claude mcp add» command, pointing at the "
                "stdio proxy. Read-only.", read_only=True, idempotent=True,
            schema={"type": "object", "properties": {}})
    def get_mcp_config(params):
        return mcp_client_config()
