#!/usr/bin/env python3
"""Generate modules/mcp/tools.json — the MCP tool catalog of the «mcp» module.

    python tools/build_mcp_catalog.py           # write modules/mcp/tools.json
    python tools/build_mcp_catalog.py --check   # exit 1 when the file is out of date

The catalog is what the stdio shim serves from ``tools/list`` without the
application running: every tool of the automation registry (name, description,
inputSchema, annotations) plus the shim-local tools (launch_app, app_status),
which the shim answers itself. A shim-local tool replaces the registry tool of
the same name; the registry keeps its own tool for in-process callers.

Run this script after changing any tool registration or the shim-local tools,
then rebuild the module archive (tools/build_modules.py --update).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "modules" / "mcp"))

CATALOG_PATH = ROOT / "modules" / "mcp" / "tools.json"


def build() -> dict:
    """The catalog as it must be: registry order, then the shim-local tools."""
    from is2_re.automation import Controller
    from is2_re.automation.controller import CONFIRM_TIMEOUT
    import shim as shim_module

    controller = Controller(None)   # registration only; no window is touched
    local_names = {tool["name"] for tool in shim_module.SHIM_LOCAL_TOOLS}
    tools: list[dict] = []
    settings: dict[str, dict] = {}
    for name, tool in controller.tools.items():
        if name in local_names:
            continue                # the shim answers this tool itself
        tools.append({"name": tool.name,
                      "description": tool.description,
                      "inputSchema": tool.schema,
                      "annotations": tool.hints()})
        # The same budget the IPC server gives the tool (a destructive tool may
        # wait for the human confirmation dialog).
        timeout = max(tool.timeout, CONFIRM_TIMEOUT) if tool.destructive else tool.timeout
        settings[name] = {"timeout": timeout}
    for entry in shim_module.SHIM_LOCAL_TOOLS:
        tools.append(entry)
    return {"format_version": 1,
            "generated_by": "tools/build_mcp_catalog.py",
            "tools": tools,
            "settings": settings}


def _render(catalog: dict) -> str:
    return json.dumps(catalog, ensure_ascii=False, indent=2) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true",
                        help="only compare the file with the registry; exit 1 when out of date")
    args = parser.parse_args(argv)

    catalog = build()
    rendered = _render(catalog)
    if args.check:
        try:
            current = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"ERROR: {CATALOG_PATH}: {exc}")
            return 1
        if current != catalog:
            print(f"ERROR: {CATALOG_PATH.relative_to(ROOT)} is out of date "
                  "(run python tools/build_mcp_catalog.py)")
            return 1
        print(f"{CATALOG_PATH.relative_to(ROOT)}: {len(catalog['tools'])} tools, up to date")
        return 0
    CATALOG_PATH.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"wrote {CATALOG_PATH.relative_to(ROOT)}: {len(catalog['tools'])} tools")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
