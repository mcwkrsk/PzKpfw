"""The stdio shim (1.5.1): lazy application launch and the stdlib MCP protocol.

The shim runs as a real subprocess with a stand-in application behind
``PZKPFW_LAUNCH_CMD``: the stand-in counts every launch, writes a discovery
file, listens on 127.0.0.1 and exits on a stop file. No real GUI ever starts
here. The checks follow the task: the application starts only for a tools/call
that needs it (never for startup, initialize, tools/list, ping or app_status),
APP_STARTING/APP_NOT_RUNNING are structured answers, stdout carries nothing but
JSON-RPC and UTF-8 Cyrillic survives the round trip.
"""
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MODULES_MCP = REPO / "modules" / "mcp"

# The stand-in application (PZKPFW_LAUNCH_CMD target): counts launches, serves
# tiny /ping and /call endpoints, writes the discovery file, exits on a stop file.
LAUNCHER_SCRIPT = r'''
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def _data_dir():
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "PzKpfw"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "PzKpfw"


folder = _data_dir()
folder.mkdir(parents=True, exist_ok=True)

# One stamp file per launch: the count is the number of files, so two
# launchers racing cannot lose a count (a shared counter file would).
(folder / f"launch-{os.getpid()}.stamp").write_text(str(time.time()), encoding="utf-8")
(folder / "launcher-last.pid").write_text(str(os.getpid()), encoding="utf-8")

stop_file = folder / "stop-launcher"
delay = float(os.environ.get("PZKPFW_TEST_DELAY", "0") or 0)
slow_call = float(os.environ.get("PZKPFW_TEST_SLOW_CALL", "0") or 0)
if delay > 0:
    end = time.time() + delay
    while time.time() < end:
        if stop_file.exists():
            sys.exit(0)
        time.sleep(0.2)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _respond(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/ping":
            self._respond(200, {"ok": True, "app": "PzKpfw", "version": "0-test",
                                "pid": os.getpid()})
        else:
            self._respond(404, {"ok": False})

    def do_POST(self):
        if self.path != "/call":
            self._respond(404, {"ok": False})
            return
        if slow_call > 0:
            time.sleep(slow_call)   # the application stays busy; the shim must
                                    # keep answering ping meanwhile
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except (ValueError, json.JSONDecodeError):
            body = {}
        answer = {"ok": True, "state": {},
                  "data": {"tool": body.get("name"), "echo": body.get("params") or {},
                           "actions": 5},
                  "text": "ok"}
        self._respond(200, answer)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
pid = os.getpid()
(folder / f"mcp-{pid}.json").write_text(json.dumps({
    "app": "PzKpfw", "version": "0-test", "pid": pid,
    "host": "127.0.0.1", "port": server.server_address[1],
    "token": "test-token", "enabled": True}), encoding="utf-8")

deadline = time.time() + 600
while time.time() < deadline:
    if stop_file.exists():
        break
    time.sleep(0.2)
'''


class _StdioClient:
    """A minimal MCP stdio client: newline-delimited JSON-RPC 2.0 over bytes."""

    def __init__(self, proc: subprocess.Popen, owner: unittest.TestCase):
        self.proc = proc
        self._owner = owner
        self._lines: "queue.Queue[bytes | None]" = queue.Queue()
        self._unmatched: list[dict] = []
        self._bad_lines: list[bytes] = []
        self._next_id = 0
        # One connection may carry several requests at once (a ping while a
        # long tools/call is in flight): id assignment, stdin writes and the
        # unmatched-answer list are shared between those threads.
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _pump(self) -> None:
        try:
            for raw in self.proc.stdout:
                self._lines.put(raw)
        finally:
            self._lines.put(None)

    def _consume(self, timeout: float):
        """One protocol message or None on EOF; protocol violations are recorded."""
        deadline = time.time() + timeout
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                return None
            try:
                raw = self._lines.get(timeout=min(remaining, 0.2))
            except queue.Empty:
                continue
            if raw is None:
                return None
            if b"\r" in raw:
                self._bad_lines.append(raw)      # the protocol is newline-only
                continue
            try:
                message = json.loads(raw.decode("utf-8", "strict"))
            except (UnicodeDecodeError, ValueError) as exc:
                self._bad_lines.append(raw)
                continue
            if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
                self._bad_lines.append(raw)
                continue
            return message

    def _write(self, obj: dict) -> None:
        with self._lock:
            self.proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            self.proc.stdin.flush()

    def request(self, method: str, params: dict | None = None, timeout: float = 60) -> dict:
        with self._lock:
            self._next_id += 1
            req_id = self._next_id
        self._write({"jsonrpc": "2.0", "id": req_id, "method": method,
                     "params": params if params is not None else {}})
        deadline = time.time() + timeout
        while time.time() < deadline:
            # A concurrent request may have parked this answer in _unmatched:
            # take it out. Messages of OTHER requests are never discarded —
            # they stay queued until their own thread picks them up.
            with self._lock:
                for index, message in enumerate(self._unmatched):
                    if message.get("id") == req_id:
                        del self._unmatched[index]
                        return message
            message = self._consume(min(0.5, max(0.05, deadline - time.time())))
            if message is None:
                if self.proc.poll() is not None:
                    raise AssertionError(f"shim exited with code {self.proc.returncode}")
                continue
            if "id" in message:
                with self._lock:
                    if message["id"] == req_id:
                        return message
                    self._unmatched.append(message)
        raise AssertionError(f"no answer to {method!r} within {timeout} s")

    def notify(self, method: str, params: dict | None = None) -> None:
        self._write({"jsonrpc": "2.0", "method": method,
                     "params": params if params is not None else {}})

    def close(self) -> None:
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)

    def assert_protocol_clean(self) -> None:
        # Any answer to a notification (or a non-JSON-RPC line) would sit here.
        self._owner.assertEqual(self._unmatched, [], "the shim answered something unexpected")
        self._owner.assertEqual(self._bad_lines, [], "stdout carried something other than JSON-RPC")


class ShimProcessTests(unittest.TestCase):
    """The shim as a subprocess; the stand-in application behind PZKPFW_LAUNCH_CMD."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.data_root = root / "data"
        self.data_root.mkdir()
        self.app_folder = self.data_root / "PzKpfw"
        self.module_dir = root / "modules" / "mcp"
        shutil.copytree(MODULES_MCP, self.module_dir,
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.launcher_script = root / "fake_app.py"
        self.launcher_script.write_text(LAUNCHER_SCRIPT, encoding="utf-8")
        self.env = dict(os.environ)
        self.env.update({"XDG_CONFIG_HOME": str(root / "cfg"), "APPDATA": str(root / "cfg"),
                         "XDG_DATA_HOME": str(self.data_root),
                         "LOCALAPPDATA": str(self.data_root),
                         "PZKPFW_SECRETS": "file", "QT_QPA_PLATFORM": "offscreen"})
        self.stderr_path = root / "shim-stderr.log"
        self._stderr_file = open(self.stderr_path, "w", encoding="utf-8")
        self.clients: list[_StdioClient] = []

    def tearDown(self):
        for client in self.clients:
            client.close()
        self._stop_launchers()
        try:
            self._stderr_file.close()
        except OSError:
            pass
        self.tmp.cleanup()

    # ---- harness helpers -------------------------------------------------------------------------------
    def launch_command(self) -> list:
        return [sys.executable, str(self.launcher_script)]

    def start_shim(self, launch_cmd: list | None = None, delay: float | None = None,
                   slow_call: float | None = None) -> _StdioClient:
        env = dict(self.env)
        if launch_cmd is not None:
            env["PZKPFW_LAUNCH_CMD"] = json.dumps(launch_cmd)
        if delay is not None:
            env["PZKPFW_TEST_DELAY"] = str(delay)
        if slow_call is not None:
            env["PZKPFW_TEST_SLOW_CALL"] = str(slow_call)
        proc = subprocess.Popen([sys.executable, str(self.module_dir / "shim.py")],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=self._stderr_file, env=env, cwd=str(self.tmp.name))
        client = _StdioClient(proc, self)
        self.clients.append(client)
        return client

    def _stop_launchers(self) -> None:
        try:
            (self.app_folder / "stop-launcher").write_text("stop", encoding="utf-8")
        except OSError:
            pass
        pids = set()
        for path in list(self.app_folder.glob("mcp-*.json")) + list(self.app_folder.glob("launcher-last.pid")):
            try:
                if path.suffix == ".json":
                    pids.add(int(json.loads(path.read_text(encoding="utf-8"))["pid"]))
                else:
                    pids.add(int(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, KeyError):
                pass
        time.sleep(0.3)
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except (OSError, ProcessLookupError):
                pass

    def launch_count(self) -> int:
        # One stamp file per launch (see LAUNCHER_SCRIPT): racing launchers
        # cannot lose a count the way a shared counter file could.
        return len(list(self.app_folder.glob("launch-*.stamp")))

    def discovery_files(self) -> list:
        return list(self.app_folder.glob("mcp-*.json"))

    def initialize(self, client: _StdioClient, version: str = "2025-06-18") -> dict:
        answer = client.request("initialize", {"protocolVersion": version,
                                               "capabilities": {},
                                               "clientInfo": {"name": "pzkpfw-tests",
                                                              "version": "0"}})
        self.assertNotIn("error", answer, answer)
        self.assertEqual(answer["result"]["protocolVersion"], version)
        client.notify("notifications/initialized")
        return answer

    # ---- the main check: nothing starts the application except a tools/call ----------------------------
    def test_application_starts_only_on_the_first_tool_call(self):
        client = self.start_shim(launch_cmd=self.launch_command())
        self.initialize(client)
        listed = client.request("tools/list")
        self.assertNotIn("error", listed, listed)
        names = {tool["name"] for tool in listed["result"]["tools"]}
        self.assertIn("launch_app", names)
        self.assertIn("app_status", names)
        self.assertGreaterEqual(len(names), 70)
        pong = client.request("ping")
        self.assertNotIn("error", pong, pong)
        status = client.request("tools/call", {"name": "app_status", "arguments": {}})
        self.assertNotIn("error", status, status)
        result = status["result"]
        self.assertTrue(result["isError"])
        self.assertFalse(result["structuredContent"]["running"])
        self.assertEqual(result["structuredContent"]["reason"], "приложение не запущено")
        # The stand-in was never started and no discovery file exists.
        self.assertEqual(self.launch_count(), 0)
        self.assertEqual(self.discovery_files(), [])
        # A call that needs the application: launched exactly once, call completed.
        called = client.request("tools/call", {"name": "get_project_summary", "arguments": {}},
                                timeout=90)
        self.assertNotIn("error", called, called)
        result = called["result"]
        self.assertFalse(result["isError"], result)
        self.assertEqual(result["structuredContent"]["data"]["tool"], "get_project_summary")
        self.assertEqual(self.launch_count(), 1)
        self.assertEqual(len(self.discovery_files()), 1)
        client.assert_protocol_clean()

    def test_launch_app_starts_once_and_repeats_do_not_duplicate(self):
        client = self.start_shim(launch_cmd=self.launch_command())
        self.initialize(client)
        first = client.request("tools/call", {"name": "launch_app", "arguments": {}}, timeout=90)
        self.assertNotIn("error", first, first)
        content = first["result"]["structuredContent"]
        self.assertTrue(content["launched"])
        self.assertTrue(content["running"])
        self.assertEqual(self.launch_count(), 1)
        second = client.request("tools/call", {"name": "launch_app", "arguments": {}}, timeout=30)
        content = second["result"]["structuredContent"]
        self.assertFalse(content["launched"], content)
        self.assertTrue(content["running"])
        self.assertEqual(self.launch_count(), 1)
        third = client.request("tools/call", {"name": "get_project_summary", "arguments": {}},
                               timeout=30)
        self.assertFalse(third["result"]["isError"], third)
        self.assertEqual(self.launch_count(), 1)
        client.assert_protocol_clean()

    def test_two_shims_open_a_single_window(self):
        # Two MCP clients mean two shim processes: the launch claim must let
        # only one of them spawn the application. Both calls race through a
        # barrier against a slow launcher, so neither sees the app in time.
        client_a = self.start_shim(launch_cmd=self.launch_command(), delay=30)
        client_b = self.start_shim(launch_cmd=self.launch_command(), delay=30)
        self.initialize(client_a)
        self.initialize(client_b)
        barrier = threading.Barrier(2, timeout=30)
        results: dict = {}

        def run(key, client):
            barrier.wait()
            results[key] = client.request("tools/call",
                                          {"name": "get_project_summary", "arguments": {}},
                                          timeout=90)

        threads = [threading.Thread(target=run, args=(key, client))
                   for key, client in (("a", client_a), ("b", client_b))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=100)
        self.assertEqual(len(results), 2, "both shims must answer")
        codes = {key: msg["result"]["structuredContent"]["error"]["code"]
                 for key, msg in results.items()}
        self.assertEqual(set(codes.values()), {"APP_STARTING"}, results)
        self.assertEqual(self.launch_count(), 1, "two shims must open one window")
        client_a.assert_protocol_clean()
        client_b.assert_protocol_clean()

    def test_slow_launcher_answers_app_starting_without_a_second_process(self):
        client = self.start_shim(launch_cmd=self.launch_command(), delay=30)
        self.initialize(client)
        first = client.request("tools/call", {"name": "get_project_summary", "arguments": {}},
                               timeout=90)
        result = first["result"]
        self.assertTrue(result["isError"])
        structured = result["structuredContent"]
        self.assertEqual(structured["error"]["code"], "APP_STARTING")
        self.assertGreater(structured["retry_after"], 0)
        self.assertEqual(self.launch_count(), 1)
        second = client.request("tools/call", {"name": "get_project_summary", "arguments": {}},
                                timeout=30)
        structured = second["result"]["structuredContent"]
        self.assertEqual(structured["error"]["code"], "APP_STARTING")
        self.assertEqual(self.launch_count(), 1, "a second window must not open")
        client.assert_protocol_clean()

    def test_app_not_found_is_structured_with_human_text(self):
        # Nothing installed near the copied module dir and no launch override:
        # the shim must not invent a launch and must answer APP_NOT_RUNNING.
        client = self.start_shim()
        self.initialize(client)
        called = client.request("tools/call", {"name": "get_project_summary", "arguments": {}},
                                timeout=30)
        self.assertNotIn("error", called, called)
        result = called["result"]
        self.assertTrue(result["isError"])
        error = result["structuredContent"]["error"]
        self.assertEqual(error["code"], "APP_NOT_RUNNING")
        self.assertNotIn("INTERNAL", error["message"])
        self.assertNotIn("HTTP 0", result["structuredContent"]["text"])
        self.assertTrue(error["message"].strip())
        client.assert_protocol_clean()

    def test_broken_launch_command_is_app_not_running(self):
        missing = Path(self.tmp.name) / "нет-такой-программы.exe"
        client = self.start_shim(launch_cmd=[str(missing)])
        self.initialize(client)
        called = client.request("tools/call", {"name": "get_project_summary", "arguments": {}},
                                timeout=30)
        error = called["result"]["structuredContent"]["error"]
        self.assertEqual(error["code"], "APP_NOT_RUNNING")
        self.assertEqual(self.launch_count(), 0)

    def test_unknown_tool_is_a_structured_error_not_rpc(self):
        client = self.start_shim(launch_cmd=self.launch_command())
        self.initialize(client)
        called = client.request("tools/call", {"name": "нет_такого", "arguments": {}})
        self.assertNotIn("error", called, called)   # not a JSON-RPC error
        self.assertTrue(called["result"]["isError"])
        self.assertEqual(called["result"]["structuredContent"]["error"]["code"], "NOT_FOUND")
        self.assertEqual(self.launch_count(), 0)

    # ---- protocol details -------------------------------------------------------------------------------
    def test_stdout_is_protocol_only_and_cyrillic_roundtrips(self):
        client = self.start_shim(launch_cmd=self.launch_command())
        self.initialize(client)
        args = {"название": "Проект «СПД» — z11 ✓", "число": 42,
                "список": ["альфа", "бэта", "γ"]}
        called = client.request("tools/call", {"name": "get_project_summary", "arguments": args},
                                timeout=90)
        self.assertFalse(called["result"]["isError"], called)
        structured = called["result"]["structuredContent"]
        self.assertEqual(structured["data"]["echo"], args)
        text = called["result"]["content"][0]["text"]
        self.assertIn("Проект «СПД»", text)
        client.assert_protocol_clean()
        # Diagnostics went to stderr and the log file, not to stdout.
        stderr_text = self.stderr_path.read_text(encoding="utf-8", errors="replace")
        self.assertIn("[pzkpfw-mcp ", stderr_text)
        self.assertTrue((self.app_folder / "logs" / "mcp-shim.log").is_file())

    def test_protocol_version_negotiation(self):
        client = self.start_shim(launch_cmd=self.launch_command())
        answer = client.request("initialize", {"protocolVersion": "2025-03-26"})
        self.assertEqual(answer["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(answer["result"]["capabilities"], {"tools": {"listChanged": False}})
        self.assertEqual(answer["result"]["serverInfo"]["name"], "PzKpfw")
        self.assertTrue(answer["result"]["serverInfo"]["version"])
        called = client.request("tools/call", {"name": "get_project_summary", "arguments": {}},
                                timeout=90)
        # 2025-03-26 predates structuredContent: the JSON stays in the text block.
        self.assertNotIn("structuredContent", called["result"])
        self.assertIn("get_project_summary", called["result"]["content"][0]["text"])

        other = self.start_shim(launch_cmd=self.launch_command())
        answer = other.request("initialize", {"protocolVersion": "1999-01-01"})
        self.assertEqual(answer["result"]["protocolVersion"], "2025-06-18")
        unknown = other.request("нет_такого_метода")
        self.assertEqual(unknown["error"]["code"], -32601)

    def test_notifications_get_no_answer(self):
        client = self.start_shim(launch_cmd=self.launch_command())
        self.initialize(client)
        client.notify("notifications/cancelled", {"requestId": "x"})
        client.notify("какое_то_уведомление")
        pong = client.request("ping")
        self.assertNotIn("error", pong)
        client.assert_protocol_clean()

    def test_ping_is_answered_during_a_long_call(self):
        # The main thread reads stdin and answers inline; tools/call runs in a
        # worker. The stand-in app delays every /call, so a ping sent while the
        # call is in flight must still be answered promptly.
        client = self.start_shim(launch_cmd=self.launch_command(), slow_call=4)
        self.initialize(client)
        box: dict = {}

        def slow_call():
            box["call"] = client.request("tools/call",
                                         {"name": "get_project_summary", "arguments": {}},
                                         timeout=60)

        thread = threading.Thread(target=slow_call)
        thread.start()
        time.sleep(1.5)            # the app is launched and the call is in flight
        pong = client.request("ping", timeout=5)
        self.assertNotIn("error", pong, "ping must be answered during a long call")
        thread.join(timeout=60)
        self.assertIn("call", box, "the long call must complete")
        self.assertFalse(box["call"]["result"]["isError"], box["call"])
        self.assertEqual(self.launch_count(), 1)
        client.assert_protocol_clean()


if __name__ == "__main__":
    unittest.main()
