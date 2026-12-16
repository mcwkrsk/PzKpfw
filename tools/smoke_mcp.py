#!/usr/bin/env python3
"""End-to-end MCP smoke test (1.5.0): AI client -> stdio proxy -> app -> project.

Flow (the spec scenario):
  open tests/data/is2_sheets_variant2.is2 -> add_action -> rename_action ->
  link_parameter -> screenshot -> undo -> export_spd_svg -> save_as.

Part A always runs over the real HTTP/JSON IPC server (real sockets).
Part B additionally launches modules/mcp/shim.py as a real subprocess and
speaks the MCP protocol over stdio; it is skipped when the «mcp» SDK is
missing. The whole script is skipped (exit 0) when PySide6 is missing.

Run from the repository root:  python tools/smoke_mcp.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
SHIM_PATH = ROOT / "modules" / "mcp" / "shim.py"
SAMPLE = ROOT / "tests" / "data" / "is2_sheets_variant2.is2"

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

try:
    import mcp  # noqa: F401
    HAVE_MCP = True
except ImportError:
    HAVE_MCP = False

FAILURES: list[str] = []


class Bail(Exception):
    """Part A could not continue; still run cleanup and the optional Part B skip."""


def check(name: str, condition, detail: str = "") -> bool:
    """Record one smoke check; returns the condition for further use."""
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}".rstrip())
        FAILURES.append(name)
    return bool(condition)


def main() -> int:
    if not HAVE_QT:
        print("smoke_mcp skipped: PySide6 is not installed")
        return 0
    if not SAMPLE.is_file():
        print(f"smoke_mcp skipped: sample project missing ({SAMPLE})")
        return 0

    with tempfile.TemporaryDirectory() as tmp:
        os.environ["XDG_CONFIG_HOME"] = os.environ["APPDATA"] = tmp
        os.environ["XDG_DATA_HOME"] = os.environ["LOCALAPPDATA"] = tmp
        os.environ["PZKPFW_SECRETS"] = "file"

        app = QApplication.instance() or QApplication([])
        from is2_re.qtui.main_window import MainWindow
        window = MainWindow()
        window.resize(1400, 860)
        window.show()

        def pump(n=8):
            for _ in range(n):
                app.processEvents()
                time.sleep(0.005)

        pump(20)
        from is2_re.automation.ipc import McpServer
        server = McpServer(window)
        window._mcp_server = server
        server.enabled = True          # the human «Разрешить управление» stand-in
        server.start()
        base = "http://127.0.0.1:%d" % server.port

        def call(name: str, params: dict | None = None, timeout: float = 60.0) -> dict:
            """One HTTP call to the app from a worker thread while the GUI pumps:
            the server marshals calls into the GUI thread, so calling from the
            GUI thread itself would deadlock."""
            import urllib.request
            body = json.dumps({"name": name, "params": params or {}}).encode("utf-8")
            request = urllib.request.Request(base + "/call", data=body,
                                             headers={"Content-Type": "application/json",
                                                      "X-PzKpfw-Token": server.token})
            box = {}

            def worker():
                try:
                    with urllib.request.urlopen(request, timeout=timeout) as response:
                        box["answer"] = json.loads(response.read().decode("utf-8"))
                except Exception as exc:  # noqa: BLE001
                    box["answer"] = {"ok": False, "error": {"code": "SMOKE", "message": str(exc)}}

            thread = threading.Thread(target=worker)
            thread.start()
            deadline = time.time() + timeout + 10
            while thread.is_alive() and time.time() < deadline:
                pump(2)
            thread.join(timeout=5)
            pump()
            return box.get("answer", {"ok": False, "error": {"code": "SMOKE", "message": "no answer"}})

        part_a_ok = True
        print("Part A: HTTP/JSON IPC flow")
        try:
            answer = call("app_status")
            if not check("app_status", answer.get("ok"), answer):
                raise Bail()
            if not check("version is 1.5.0", answer.get("data", {}).get("version") == "1.5.0", answer):
                raise Bail()

            answer = call("open_project", {"path": str(SAMPLE)})
            if not check("open_project", answer.get("ok"), answer):
                raise Bail()
            if not check("project opened", answer.get("data", {}).get("actions", 0) > 3, answer):
                raise Bail()

            answer = call("add_action", {"name": "MCP smoke действие"})
            if not check("add_action", answer.get("ok"), answer):
                raise Bail()
            new_id = answer["data"]["id"]
            new_code = answer["data"]["code"]
            if not check("add_action returns id and code", bool(new_id) and bool(new_code), answer):
                raise Bail()

            answer = call("rename_action", {"action": new_code, "name": "MCP smoke переименовано"})
            if not check("rename_action by code", answer.get("ok"), answer):
                raise Bail()

            # link_parameter needs an existing parameter; create one when the sample has none.
            answer = call("list_parameters")
            params = answer.get("data") or [] if answer.get("ok") else []
            if not params:
                answer = call("add_parameter", {"sign": "D9", "name": "MCP smoke параметр"})
                if not check("add_parameter", answer.get("ok"), answer):
                    raise Bail()
                params = [{"id": answer["data"]["id"], "sign": answer["data"].get("sign", "")}]
            param_ref = str(params[0].get("id") or params[0].get("sign"))
            answer = call("link_parameter", {"action": new_id, "param": param_ref, "marker": "+"})
            if not check("link_parameter", answer.get("ok"), answer):
                raise Bail()

            answer = call("screenshot", {"target": "window"})
            png = answer.get("data", {}).get("png_base64", "") if answer.get("ok") else ""
            if not check("screenshot returns PNG", answer.get("ok") and len(png) > 100, answer):
                raise Bail()

            answer = call("get_action", {"action": new_id})
            links_before = answer.get("data", {}).get("links", []) if answer.get("ok") else None
            if not check("matrix link created", bool(links_before), answer):
                raise Bail()

            answer = call("undo")
            if not check("undo", answer.get("ok"), answer):
                raise Bail()
            answer = call("get_action", {"action": new_id})
            links_after = answer.get("data", {}).get("links", []) if answer.get("ok") else None
            if not check("undo rolled back the last MCP edit (the link)", links_after == [], answer):
                raise Bail()

            svg_target = Path(tmp) / "spd.svg"
            answer = call("export_spd_svg", {"path": str(svg_target)}, timeout=120.0)
            if not check("export_spd_svg", answer.get("ok") and svg_target.is_file(), answer):
                raise Bail()

            copy_target = Path(tmp) / "copy.is2"
            answer = call("save_as", {"path": str(copy_target)})
            if not check("save_as", answer.get("ok") and copy_target.is_file(), answer):
                raise Bail()
            if not check("project clean after save_as", answer.get("data", {}).get("dirty") is False, answer):
                raise Bail()

            # refused when the human has not allowed control
            server.enabled = False
            answer = call("app_status")
            if not check("disabled app refuses calls",
                         not answer.get("ok") and answer.get("error", {}).get("code") == "MCP_DISABLED_IN_APP",
                         answer):
                raise Bail()
            server.enabled = True
        except Bail:
            part_a_ok = False
        finally:
            if HAVE_MCP and part_a_ok:
                print("Part B: stdio proxy over the real MCP protocol")
                run_stdio_part(pump)
            else:
                print("Part B: skipped (the «mcp» SDK is not installed)" if not HAVE_MCP
                      else "Part B: skipped (Part A failed)")
            server.stop()
            window._mcp_server = None
            window.session.doc = None
            window.close()
            pump()

    return finish()


def run_stdio_part(pump) -> None:
    """Launch the shim as a subprocess and speak MCP over its stdio."""
    async def roundtrip():
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        params = StdioServerParameters(command=sys.executable, args=[str(SHIM_PATH)])
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                names = {tool.name for tool in tools.tools}
                result = await session.call_tool("get_project_summary", {})
                payload = None
                for block in result.content:
                    text = getattr(block, "text", None)
                    if text:
                        try:
                            payload = json.loads(text)
                            break
                        except json.JSONDecodeError:
                            continue
                return names, payload

    box = {}

    def worker():
        try:
            box["result"] = asyncio.run(roundtrip())
        except Exception as exc:  # noqa: BLE001
            box["result"] = ("error", exc)

    thread = threading.Thread(target=worker)
    thread.start()
    deadline = time.time() + 90
    while thread.is_alive() and time.time() < deadline:
        pump(2)
    thread.join(timeout=5)
    pump()
    result = box.get("result")
    if isinstance(result, tuple) and result and result[0] == "error":
        check("stdio MCP roundtrip", False, result[1])
        return
    names, payload = result
    check("stdio MCP lists the application tools", len(names) >= 70, f"{len(names)} tools")
    check("stdio MCP call works", bool(payload and payload.get("ok")), payload)
    check("stdio MCP returns project data", bool(payload and payload.get("data", {}).get("actions", 0) > 3),
          payload)


def finish() -> int:
    if FAILURES:
        print(f"smoke_mcp FAILED: {len(FAILURES)} check(s): {', '.join(FAILURES)}")
        return 1
    print("MCP smoke checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
