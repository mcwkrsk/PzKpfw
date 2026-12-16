"""The «mcp» module (1.5.0): the Qt panel and the stdio shim proxy logic.

The shim is tested against a real in-process application server over real
sockets; the panel is tested with a minimal ModuleAPI stand-in. Skipped when
PySide6 (panel) or the «mcp» SDK (tool registration) is missing.
"""
import importlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
MODULES_MCP = REPO / "modules" / "mcp"

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QWidget
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

try:
    import mcp  # noqa: F401
    HAVE_MCP = True
except ImportError:
    HAVE_MCP = False

SAMPLE = Path(__file__).parent / "data" / "is2_sheets_variant2.is2"


def _ensure_module_path():
    if str(MODULES_MCP) not in sys.path:
        sys.path.insert(0, str(MODULES_MCP))


def _import_shim():
    _ensure_module_path()
    return importlib.import_module("shim")


class _FakeApi:
    """The few ModuleAPI methods the panel uses."""

    def __init__(self, server):
        self._server = server
        self.commands = []
        self.notified = []

    @property
    def toolkit(self):
        return "qt"

    def automation(self):
        return self._server

    def notify(self, text):
        self.notified.append(text)

    def add_side_panel(self, title, build, button=None, tooltip=""):
        frame = QWidget()
        build(frame)
        handle = mock.Mock()
        return handle

    def add_menu_command(self, label, callback):
        self.commands.append((label, callback))


@unittest.skipUnless(HAVE_QT, "PySide6 is not installed")
class McpPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name, "APPDATA": self.tmp.name,
                                                "XDG_DATA_HOME": self.tmp.name, "LOCALAPPDATA": self.tmp.name,
                                                "PZKPFW_SECRETS": "file"})
        self.env.start()
        from is2_re.qtui.main_window import MainWindow
        self.window = MainWindow()
        self.window.show()
        self.pump(20)
        from is2_re.automation.ipc import McpServer
        self.server = McpServer(self.window)
        self.window._mcp_server = self.server
        self.api = _FakeApi(self.server)
        _ensure_module_path()
        from mcp_module.qt_panel import McpPanel
        self.panel = McpPanel(self.api, QWidget())

    def tearDown(self):
        self.panel.timer.stop()
        self.server.stop()
        self.window._mcp_server = None
        self.window.session.doc = None
        self.window.close()
        self.window.deleteLater()
        self.pump()
        self.env.stop()
        self.tmp.cleanup()

    def pump(self, n=8):
        for _ in range(n):
            self.app.processEvents()
            time.sleep(0.005)

    def test_panel_starts_listening_and_is_disabled_by_default(self):
        self.assertTrue(self.server.running)
        self.assertFalse(self.server.enabled)
        self.assertTrue(self.server.discovery_path.exists())
        self.assertIn("127.0.0.1", self.panel.status_label.text())

    def test_enable_toggle_and_disable(self):
        self.panel.enable_box.setChecked(True)
        self.pump()
        self.assertTrue(self.server.enabled)
        self.assertIn("разрешены", self.panel.status_label.text())
        self.panel._disable()
        self.pump()
        self.assertFalse(self.server.enabled)
        self.assertFalse(self.panel.enable_box.isChecked())

    def test_confirm_dangerous_binding(self):
        self.panel.confirm_box.setChecked(False)
        self.pump()
        self.assertFalse(self.server.controller.confirm_dangerous)
        self.panel.confirm_box.setChecked(True)
        self.pump()
        self.assertTrue(self.server.controller.confirm_dangerous)

    def test_status_bar_indicator(self):
        self.window._mcp_server = self.server
        self.window._refresh_mcp_indicator()
        self.assertTrue(self.window.mcp_indicator.isVisible())
        self.assertIn("выключено", self.window.mcp_indicator.text())
        self.server.enabled = True
        self.window._refresh_mcp_indicator()
        self.assertIn("разрешено", self.window.mcp_indicator.text())
        self.server.enabled = False

    def test_config_copies_valid_json(self):
        from mcp_module.qt_panel import SHIM_PATH
        self.assertTrue(SHIM_PATH.is_file(), SHIM_PATH)
        self.panel._copy_config("claude_desktop")
        text = QApplication.clipboard().text()
        config = json.loads(text)
        self.assertIn("mcpServers", config)
        entry = config["mcpServers"]["pzkpfw"]
        self.assertEqual(entry["args"], [str(SHIM_PATH)])
        self.panel._copy_cli()
        cli = QApplication.clipboard().text()
        self.assertTrue(cli.startswith("claude mcp add pzkpfw -- "))
        self.assertIn(str(SHIM_PATH), cli)

    def test_register_qt_adds_panel_and_command(self):
        _ensure_module_path()
        import mcp_module
        from is2_re.automation.ipc import McpServer
        api = _FakeApi(McpServer(self.window))
        mcp_module.register(api)
        try:
            self.assertEqual([label for label, _cb in api.commands], ["MCP-управление"])
            self.assertTrue(api._server.running)
        finally:
            api._server.stop()


@unittest.skipUnless(HAVE_QT, "PySide6 is not installed")
class ShimProxyTests(unittest.TestCase):
    """The shim against a real in-process server over real sockets."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name, "APPDATA": self.tmp.name,
                                                "XDG_DATA_HOME": self.tmp.name, "LOCALAPPDATA": self.tmp.name,
                                                "PZKPFW_SECRETS": "file"})
        self.env.start()
        from is2_re.qtui.main_window import MainWindow
        self.window = MainWindow()
        self.window.show()
        self.pump(20)
        from is2_re.automation.ipc import McpServer
        self.server = McpServer(self.window)
        self.server.controller.confirm_dangerous = False
        self.server.enabled = True
        self.server.start()
        self.window.open_project(str(SAMPLE))
        self.pump()
        self.shim = _import_shim()

    def tearDown(self):
        self.server.stop()
        self.window.session.doc = None
        self.window.close()
        self.window.deleteLater()
        self.pump()
        self.env.stop()
        self.tmp.cleanup()

    def pump(self, n=8):
        for _ in range(n):
            self.app.processEvents()
            time.sleep(0.005)

    def run_pumped(self, fn, *args, timeout=40):
        """Run fn(*args) in a worker thread while the GUI thread pumps events:
        the server marshals calls into the GUI thread, so a call made from the
        GUI thread itself would deadlock."""
        box = {}

        def worker():
            try:
                box["result"] = fn(*args)
            except Exception as exc:  # noqa: BLE001
                box["result"] = ("error", exc)

        thread = threading.Thread(target=worker)
        thread.start()
        deadline = time.time() + timeout
        while thread.is_alive() and time.time() < deadline:
            self.pump(2)
        thread.join(timeout=5)
        result = box.get("result")
        if isinstance(result, tuple) and result and result[0] == "error":
            raise result[1]
        return result

    def test_discovery_finds_the_running_app(self):
        info = self.shim._discover()
        self.assertIsNotNone(info)
        self.assertEqual(info["pid"], os.getpid())
        self.assertEqual(info["port"], self.server.port)
        self.assertEqual(info["token"], self.server.token)

    def test_call_proxies_to_the_controller(self):
        info = self.shim._discover()
        answer = self.run_pumped(self.shim._call, info, "get_project_summary", {}, 30.0)
        self.assertTrue(answer["ok"], answer)
        self.assertGreater(answer["data"]["actions"], 3)

    def test_call_is_refused_when_disabled(self):
        self.server.enabled = False
        info = self.shim._discover()
        answer = self.run_pumped(self.shim._call, info, "app_status", {}, 30.0)
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"]["code"], "MCP_DISABLED_IN_APP")

    def test_call_rediscovers_after_a_restart(self):
        # M4: a restarted application listens on a new port with a new token;
        # the shim must rebind instead of failing forever.
        info = self.shim._discover()
        conn = dict(info)          # the shim updates its own connection dict in place
        old_port = conn["port"]
        self.server.stop()         # the old instance is gone, with its discovery file
        self.server.start()        # «restarted»: new port, new token
        answer = self.run_pumped(self.shim._call, conn, "get_project_summary", {}, 30.0)
        self.assertTrue(answer["ok"], answer)
        self.assertNotEqual(conn["port"], old_port)
        self.assertEqual(conn["port"], self.server.port)
        self.assertEqual(conn["token"], self.server.token)

    def test_busy_app_is_not_repeated(self):
        # N1: a tool that outlives the proxy budget must answer TIMEOUT once —
        # the call may still complete in the app, so repeating it is forbidden.
        import socketserver
        calls = []

        def slow(params):
            calls.append(1)
            time.sleep(1.5)
            return {"slept": True}

        fit = self.server.controller.tools["fit"]
        self.server.controller.tools["mcp_test_slow"] = type(fit)(
            "mcp_test_slow", slow, "test", {"type": "object", "properties": {}},
            False, False, False, 0.0)
        try:
            conn = self.shim._discover()
            started = time.time()
            # The handler's late answer would arrive on a socket the proxy closed.
            with mock.patch.object(socketserver.BaseServer, "handle_error",
                                   lambda *args: None):
                answer = self.run_pumped(self.shim._call, conn, "mcp_test_slow", {}, 0.5)
            self.assertFalse(answer["ok"])
            self.assertEqual(answer["error"]["code"], "TIMEOUT")
            # Let the application finish the call it was still running, then make
            # sure nothing was repeated.
            deadline = started + 3.5
            while time.time() < deadline:
                self.pump(2)
            self.assertEqual(len(calls), 1, "a busy application must not get a repeated call")
        finally:
            self.server.controller.tools.pop("mcp_test_slow", None)

    @unittest.skipUnless(HAVE_MCP, "the «mcp» SDK is not installed")
    def test_register_tools_uses_the_application_schema(self):
        import asyncio
        from mcp.server.fastmcp import FastMCP
        info = self.shim._discover()
        base = f"http://{info['host']}:{info['port']}"
        _status, answer = self.shim._http_json(base + "/tools", token=info["token"], timeout=5.0)
        specs = answer["tools"]
        mcp = FastMCP("test")
        count = self.shim._register_tools(mcp, info, specs)
        self.assertEqual(count, len(specs))
        listed = asyncio.run(mcp.list_tools())
        self.assertEqual({t.name for t in listed}, {s["name"] for s in specs})
        by_name = {t.name: t for t in listed}
        self.assertTrue(by_name["get_project_summary"].annotations.readOnlyHint)
        self.assertTrue(by_name["delete_action"].annotations.destructiveHint)
        text = self.run_pumped(lambda: asyncio.run(mcp._tool_manager.call_tool("get_project_summary", {})))
        payload = json.loads(text)   # the wrapper returns the app answer as JSON text
        self.assertTrue(payload["ok"], payload)


if __name__ == "__main__":
    unittest.main()
