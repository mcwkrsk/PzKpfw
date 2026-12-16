#!/usr/bin/env python3
"""End-to-end MCP smoke test (1.5.1): AI client -> stdio proxy -> app -> project.

Flow (the spec scenario):
  open tests/data/is2_sheets_variant2.is2 -> add_action -> rename_action ->
  link_parameter -> screenshot -> undo -> export_spd_svg -> save_as.

Part A always runs over the real HTTP/JSON IPC server (real sockets).
Part B additionally launches modules/mcp/shim.py as a real subprocess and
speaks the MCP protocol over its stdio with a stdlib JSON-RPC client — the
shim needs no SDK. The whole script is skipped (exit 0) when PySide6 is missing.

Run from the repository root:  python tools/smoke_mcp.py
"""
from __future__ import annotations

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
            from is2_re import __version__
            answer = call("app_status")
            if not check("app_status", answer.get("ok"), answer):
                raise Bail()
            if not check(f"version is {__version__}",
                         answer.get("data", {}).get("version") == __version__, answer):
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
            if part_a_ok:
                print("Part B: stdio proxy over the real MCP protocol")
                run_stdio_part(pump)
            else:
                print("Part B: skipped (Part A failed)")
            server.stop()
            window._mcp_server = None
            window.session.doc = None
            window.close()
            pump()

    return finish()


def run_stdio_part(pump) -> None:
    """Launch the shim as a subprocess and speak MCP over its stdio.

    A stdlib JSON-RPC client: the shim needs no SDK, and passing the whole
    environment explicitly guarantees the shim sees the same data dir (the
    official SDK client otherwise inherits only a safe subset of variables)."""
    import subprocess

    env = dict(os.environ)
    proc = subprocess.Popen([sys.executable, str(SHIM_PATH)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=env, cwd=str(ROOT))
    lines: list[str] = []

    def reader():
        try:
            for raw in proc.stdout:
                lines.append(raw.decode("utf-8", "replace"))
        except OSError:
            pass

    threading.Thread(target=reader, daemon=True).start()

    def send(obj: dict) -> None:
        proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
        proc.stdin.flush()

    def wait_for(match, timeout: float = 60.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            while lines:
                line = lines.pop(0).strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if match(message):
                    return message
            if proc.poll() is not None and not lines:
                return None
            pump(2)
        return None

    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                         "clientInfo": {"name": "smoke_mcp", "version": "0"}}})
        init = wait_for(lambda m: m.get("id") == 1)
        if not check("stdio MCP initialize", bool(init and "result" in init), init):
            return
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        listed = wait_for(lambda m: m.get("id") == 2)
        names = set()
        if listed and "result" in listed:
            names = {tool["name"] for tool in listed["result"].get("tools", [])}
        check("stdio MCP lists the application tools", len(names) >= 70, f"{len(names)} tools")
        check("stdio MCP lists the local tools", {"launch_app", "app_status"} <= names,
              sorted(names)[:5])
        send({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
              "params": {"name": "get_project_summary", "arguments": {}}})
        called = wait_for(lambda m: m.get("id") == 3, timeout=90)
        payload = None
        if called and "result" in called:
            for block in called["result"].get("content", []):
                if block.get("type") == "text":
                    try:
                        payload = json.loads(block.get("text", ""))
                        break
                    except ValueError:
                        continue
        check("stdio MCP call works", bool(payload and payload.get("ok")), called)
        check("stdio MCP returns project data",
              bool(payload and payload.get("data", {}).get("actions", 0) > 3), payload)
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def finish() -> int:
    if FAILURES:
        print(f"smoke_mcp FAILED: {len(FAILURES)} check(s): {', '.join(FAILURES)}")
        return 1
    print("MCP smoke checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
