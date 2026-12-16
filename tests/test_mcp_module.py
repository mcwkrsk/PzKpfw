"""The «mcp» module (1.5.1): the Qt panel, the stdio shim proxy logic and the
client configurations.

The shim is tested against a real in-process application server over real
sockets; the panel is tested with a minimal ModuleAPI stand-in. The panel tests
are skipped when PySide6 is missing; the optional SDK client test is skipped
when the «mcp» SDK is missing (the shim itself needs no SDK).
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

    def test_enable_choice_persists_between_launches(self):
        # «Разрешить управление» is a setting now (mcp_enabled, 1.5.1): an
        # application started by the stdio proxy must not ask for the click again.
        from is2_re.automation import Controller
        again = Controller(self.window)
        self.assertFalse(again.enabled)          # off by default, fresh settings
        again.enabled = True
        third = Controller(self.window)          # the next "launch"
        self.assertTrue(third.enabled)           # restored from the settings
        self.panel.enable_box.setChecked(True)
        self.pump()
        self.assertTrue(self.server.enabled)
        fourth = Controller(self.window)
        self.assertTrue(fourth.enabled)
        self.panel._disable()                    # «Отключить» saves false at once
        self.pump()
        self.assertFalse(self.server.enabled)
        fifth = Controller(self.window)
        self.assertFalse(fifth.enabled)

    def test_disabled_app_message_names_the_panel(self):
        # The refusal carries human words: where to click. _Server.dispatch()
        # answers MCP_DISABLED_IN_APP before touching the GUI thread, so it is
        # safe to call directly here. The wording is checked in Russian (the
        # source language), whatever the process-wide locale happens to be.
        from is2_re import i18n
        previous = i18n.get_language()
        try:
            i18n.set_language("ru", persist=False)
            self.server.enabled = False
            answer = self.server.server.dispatch("app_status", {})
        finally:
            i18n.set_language(previous, persist=False)
        self.assertEqual(answer["error"]["code"], "MCP_DISABLED_IN_APP")
        self.assertIn("Разрешить управление", answer["error"]["message"])
        self.assertIn("панель MCP", answer["error"]["message"])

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
        from mcp_module.config import SHIM_PATH
        self.assertTrue(SHIM_PATH.is_file(), SHIM_PATH)
        self.panel._copy_config("claude_desktop")
        text = QApplication.clipboard().text()
        config = json.loads(text)
        self.assertIn("mcpServers", config)
        entry = config["mcpServers"]["pzkpfw"]
        # The stdio proxy needs a console Python and UTF-8 mode (1.5.1).
        self.assertEqual(entry["args"], ["-X", "utf8", str(SHIM_PATH)])
        self.assertNotIn("pythonw", Path(entry["command"]).name.lower())
        self.panel._copy_config("opencode")
        config = json.loads(QApplication.clipboard().text())
        server = config["mcp"]["servers"]["pzkpfw"]
        self.assertEqual(server["type"], "local")
        self.assertEqual(server["command"], [entry["command"], "-X", "utf8", str(SHIM_PATH)])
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
    def test_sdk_client_lists_and_calls_over_stdio(self):
        # An independent check of our stdio protocol: the official SDK client
        # talks to the shim over real pipes. The full environment is passed on
        # purpose: the SDK otherwise inherits only a safe subset (no
        # XDG_DATA_HOME), which would hide the application's discovery folder.
        import asyncio
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client
        from mcp_module.config import SHIM_PATH

        async def roundtrip():
            params = StdioServerParameters(command=sys.executable, args=[str(SHIM_PATH)],
                                           env=dict(os.environ))
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    result = await session.call_tool("get_project_summary", {})
                    return {tool.name for tool in tools.tools}, result

        names, result = self.run_pumped(lambda: asyncio.run(roundtrip()), timeout=90)
        self.assertGreaterEqual(len(names), 70)
        self.assertIn("launch_app", names)
        self.assertIn("app_status", names)
        self.assertFalse(result.isError, result)
        payload = None
        for block in result.content:
            text = getattr(block, "text", None)
            if text:
                try:
                    payload = json.loads(text)
                    break
                except json.JSONDecodeError:
                    continue
        self.assertIsNotNone(payload)
        self.assertTrue(payload["ok"], payload)
        self.assertGreater(payload["data"]["actions"], 3)


class ShimCleanupTests(unittest.TestCase):
    """Junk cleanup in the data folder: broken discovery files and orphaned
    claim temp files must not accumulate (review rounds 3-4)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": self.tmp.name, "APPDATA": self.tmp.name,
            "XDG_DATA_HOME": self.tmp.name, "LOCALAPPDATA": self.tmp.name,
            "PZKPFW_SECRETS": "file"})
        self.env.start()
        self.shim = _import_shim()
        self.data = self.shim._data_dir()
        self.data.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    @staticmethod
    def _dead_pid() -> int:
        """A pid that existed and is now gone (deterministic on every OS)."""
        import subprocess
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        time.sleep(0.2)
        return proc.pid

    def test_broken_discovery_file_of_a_dead_process_is_removed(self):
        # A truncated file carries no pid of its own: the file name does.
        dead = self._dead_pid()
        broken = self.data / f"{self.shim.DISCOVERY_PREFIX}{dead}.json"
        broken.write_text('{"app": "PzKpfw", "pid": 99', encoding="utf-8")
        self.shim._discover()
        self.assertFalse(broken.exists(), "a dead process's broken record must be cleaned")
        # A broken record of a LIVE process survives: it may still be written.
        young = self.data / f"{self.shim.DISCOVERY_PREFIX}{os.getpid()}.json"
        young.write_text('{"app": "PzKpfw"', encoding="utf-8")
        self.shim._discover()
        self.assertTrue(young.exists(), "a live process's record must survive")
        young.unlink()

    def test_orphaned_claim_temp_files_are_swept(self):
        # A temp file older than a few minutes can only be an orphan of a
        # shim killed mid-claim; a young one belongs to a running claim.
        # The orphan carries a FOREIGN pid: _claim_pending only ever touches
        # its own temp name, so only the sweep can remove this file — the
        # assertion below genuinely tests the sweep.
        old = self.data / "launch.pending.424242.tmp"
        old.write_text("junk", encoding="utf-8")
        past = time.time() - 600
        os.utime(old, (past, past))
        fresh = self.data / "launch.pending.fresh.tmp"
        fresh.write_text("junk", encoding="utf-8")
        try:
            self.assertTrue(self.shim._claim_pending(None))
            self.assertFalse(old.exists(), "an orphaned temp file must be swept")
            self.assertTrue(fresh.exists(), "a young temp file belongs to a running claim")
        finally:
            self.shim._clear_pending()
            fresh.unlink(missing_ok=True)


class ClientConfigTests(unittest.TestCase):
    """The configurations the panel copies and get_mcp_config returns (1.5.1)."""

    def setUp(self):
        _ensure_module_path()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _fake_runtime(self, with_python: bool) -> Path:
        runtime = self.root / "папка с пробелами" / "runtime"
        runtime.mkdir(parents=True)
        pythonw = runtime / "pythonw.exe"
        pythonw.write_bytes(b"")
        if with_python:
            (runtime / "python.exe").write_bytes(b"")
        return pythonw

    def test_pythonw_is_replaced_by_console_python(self):
        from mcp_module.config import client_config, console_python
        pythonw = self._fake_runtime(with_python=True)
        command, warning = console_python(str(pythonw))
        self.assertEqual(Path(command).name, "python.exe")
        self.assertEqual(warning, "")
        config, warning = client_config("claude_desktop", executable=str(pythonw))
        entry = config["mcpServers"]["pzkpfw"]
        self.assertEqual(entry["command"], command)
        self.assertEqual(warning, "")

    def test_missing_console_python_warns(self):
        from mcp_module.config import console_python
        pythonw = self._fake_runtime(with_python=False)
        command, warning = console_python(str(pythonw))
        self.assertEqual(command, str(pythonw))     # best effort, but the panel must warn
        self.assertTrue(warning.strip())

    def test_opencode_format_is_a_local_command_list(self):
        from mcp_module.config import client_config
        shim = self.root / "модули с пробелами" / "shim.py"
        shim.parent.mkdir(parents=True)
        shim.write_text("", encoding="utf-8")
        config, _warning = client_config("opencode", executable=r"C:\путь\python.exe",
                                         shim_path=shim)
        server = config["mcp"]["servers"]["pzkpfw"]
        self.assertEqual(server["type"], "local")
        self.assertEqual(server["command"], [r"C:\путь\python.exe", "-X", "utf8", str(shim)])
        # JSON round trip: spaces and Cyrillic survive.
        again = json.loads(json.dumps(config, ensure_ascii=False))
        self.assertEqual(again, config)

    def test_other_clients_keep_their_shapes(self):
        from mcp_module.config import cli_command, client_config
        shim = self.root / "shim.py"
        config, _w = client_config("vscode", executable="python", shim_path=shim)
        self.assertEqual(config["servers"]["pzkpfw"]["args"], ["-X", "utf8", str(shim)])
        config, _w = client_config("cursor", executable="python", shim_path=shim)
        self.assertEqual(config["mcpServers"]["pzkpfw"]["args"], ["-X", "utf8", str(shim)])
        cli = cli_command(executable="python", shim_path=shim)
        self.assertTrue(cli.startswith("claude mcp add pzkpfw -- "))
        self.assertIn("-X utf8", cli)
        self.assertIn(str(shim), cli)

    def test_cli_quotes_paths_with_spaces(self):
        # A Windows user folder routinely contains spaces (and Cyrillic): the
        # «claude mcp add» line must quote each part, not join it raw. The
        # quoting is platform-aware: cmd needs double quotes (list2cmdline),
        # POSIX sh uses single quotes (shlex.join).
        import shlex
        from mcp_module.config import cli_command
        shim = self.root / "модули с пробелами" / "shim.py"
        exe = r"C:\Users\Иван Петров\python.exe"
        cli = cli_command(executable=exe, shim_path=shim)
        self.assertTrue(cli.startswith("claude mcp add pzkpfw -- "))
        if os.name == "nt":
            self.assertIn(f'"{exe}"', cli)
            self.assertIn(f'"{shim}"', cli)
        else:
            self.assertIn(shlex.quote(exe), cli)
            self.assertIn(shlex.quote(str(shim)), cli)


class GetMcpConfigToolTests(unittest.TestCase):
    """get_mcp_config returns the same configuration as the panel."""

    def test_tool_returns_all_clients(self):
        sys.path.insert(0, str(REPO / "src"))
        from is2_re.automation import tools_modules
        config = tools_modules.mcp_client_config()
        self.assertIn("mcpServers", config["claude_desktop"])
        self.assertIn("mcpServers", config["cursor"])
        self.assertIn("servers", config["vscode"])
        server = config["opencode"]["mcp"]["servers"]["pzkpfw"]
        self.assertEqual(server["type"], "local")
        self.assertEqual(server["command"][:2], [server["command"][0], "-X"])
        self.assertIn("-X utf8", config["claude_cli"])
        self.assertEqual(json.loads(config["json"]), config["claude_desktop"])
        # The registry serves exactly this configuration.
        from is2_re.automation import Controller
        controller = Controller(None)
        tool = controller.tools["get_mcp_config"]
        self.assertEqual(tool.func({}), config)


class ToolsCatalogTests(unittest.TestCase):
    """modules/mcp/tools.json is generated from the registry (1.5.1)."""

    def test_tools_json_matches_the_registry(self):
        sys.path.insert(0, str(REPO / "tools"))
        import build_mcp_catalog
        catalog = build_mcp_catalog.build()
        on_disk = json.loads((MODULES_MCP / "tools.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk, catalog)
        names = [tool["name"] for tool in catalog["tools"]]
        self.assertEqual(len(names), len(set(names)), "duplicate tool names")
        for tool in catalog["tools"]:
            self.assertEqual(tool["inputSchema"].get("type"), "object", tool["name"])
            self.assertIn("readOnlyHint", tool["annotations"], tool["name"])
        self.assertIn("launch_app", names)
        self.assertIn("app_status", names)

    def test_build_script_check_passes(self):
        import subprocess
        result = subprocess.run([sys.executable, str(REPO / "tools" / "build_mcp_catalog.py"),
                                 "--check"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
