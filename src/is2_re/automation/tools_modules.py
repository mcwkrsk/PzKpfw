"""Module tools: read-only information only.

Installing, uninstalling and enabling modules stays a human action («Управление
модулями»); the MCP layer never touches it.
"""
from __future__ import annotations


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
                "Cursor and VS Code plus the «claude mcp add» command, pointing at the running "
                "stdio proxy. Read-only.", read_only=True, idempotent=True,
            schema={"type": "object", "properties": {}})
    def get_mcp_config(params):
        import json
        import sys
        from pathlib import Path
        proxy = Path(__file__).resolve().parents[3] / "modules" / "mcp" / "shim.py"
        command = [sys.executable, str(proxy)]
        entry = {"command": command[0], "args": command[1:]}
        return {
            "claude_desktop": {"mcpServers": {"pzkpfw": entry}},
            "cursor": {"mcpServers": {"pzkpfw": entry}},
            "vscode": {"servers": {"pzkpfw": entry}},
            "claude_cli": "claude mcp add pzkpfw -- " + " ".join(command),
            "json": json.dumps({"mcpServers": {"pzkpfw": entry}}, ensure_ascii=False, indent=2),
        }
