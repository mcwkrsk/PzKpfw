"""Local HTTP/JSON IPC (1.5.0): the bridge between the stdio MCP proxy and the GUI.

The server listens on 127.0.0.1 only, on a random free port, guarded by a random
secret token written into a discovery file ``mcp-<pid>.json`` inside
``installation.data_dir()``. Requests arrive in worker threads, are marshalled
into the GUI thread through a queued QObject signal and answered through a
``concurrent.futures.Future``; one call runs at a time.

When «Разрешить управление» is off in the app, every call answers
``MCP_DISABLED_IN_APP`` — the proxy passes that through to the AI client.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from concurrent.futures import Future, TimeoutError as FutureTimeout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PySide6.QtCore import QObject, Signal

from .. import __version__
from ..installation import data_dir
from .controller import CONFIRM_TIMEOUT, DEFAULT_TIMEOUT, Controller

DISCOVERY_PREFIX = "mcp-"
MAX_BODY = 1 << 20  # 1 MiB is enough for every command (screenshots come back, not go in)
# The HTTP worker waits for the GUI thread this long beyond the tool's own timeout.
DISPATCH_MARGIN = 10.0


def _effective_timeout(tool) -> float:
    """Base seconds the dispatcher gives a tool. A destructive tool may wait for
    the human confirmation dialog (up to CONFIRM_TIMEOUT), so it never gets less.
    /tools reports this value, so the stdio proxy budgets its client call beyond
    the app window instead of repeating a call the application still runs."""
    if tool is None:
        return DEFAULT_TIMEOUT
    if tool.destructive:
        return max(tool.timeout, CONFIRM_TIMEOUT)
    return tool.timeout


class _Dispatcher(QObject):
    """Lives in the GUI thread; every queued call runs controller.execute there."""
    call = Signal(object)

    def __init__(self, controller: Controller):
        super().__init__()
        self.controller = controller
        self.call.connect(self._run)  # auto: queued when emitted from a worker thread

    def _run(self, request):
        future = request["future"]
        try:
            answer = self.controller.execute(request["name"], request["params"])
        except Exception as exc:  # noqa: BLE001 - the worker thread must get an answer
            answer = None
            error = exc
        else:
            error = None
        try:  # a timed-out client already gave up: setting the result then is a no-op
            if error is None:
                future.set_result(answer)
            else:
                future.set_exception(error)
        except Exception:  # noqa: BLE001 - the future is already done
            pass


class _Handler(BaseHTTPRequestHandler):
    server_version = f"PzKpfw/{__version__}"

    # ---- plumbing -------------------------------------------------------------------------------------
    def log_message(self, *args):  # keep the console clean
        pass

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        server = self.server
        if self.headers.get("Host", "") not in (f"127.0.0.1:{server.server_port}",
                                                f"localhost:{server.server_port}"):
            return False
        origin = self.headers.get("Origin")
        if origin is not None:
            from urllib.parse import urlparse
            try:
                host = urlparse(origin).hostname
            except ValueError:
                return False
            if host not in ("127.0.0.1", "localhost"):
                return False
        token = self.headers.get("X-PzKpfw-Token") or ""
        if not token and self.headers.get("Authorization", "").startswith("Bearer "):
            token = self.headers["Authorization"][7:]
        try:
            return secrets.compare_digest(token, server.token)
        except TypeError:
            return False   # a non-ASCII token header is simply not the secret

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            raise ValueError("bad Content-Length")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    # ---- routes ---------------------------------------------------------------------------------------
    def do_GET(self):
        if not self._authorized():
            self._send(403, {"ok": False, "error": {"code": "BAD_REQUEST", "message": "forbidden"}})
            return
        if self.path == "/ping":
            self._send(200, {"ok": True, "app": "PzKpfw", "version": __version__, "pid": os.getpid()})
        elif self.path == "/tools":
            controller = self.server.controller
            self._send(200, {"ok": True, "tools": [
                {"name": tool.name, "description": tool.description, "schema": tool.schema,
                 "hints": tool.hints(), "timeout": _effective_timeout(tool)}
                for tool in controller.tools.values()]})
        else:
            self._send(404, {"ok": False, "error": {"code": "NOT_FOUND", "message": f"no route {self.path}"}})

    def do_POST(self):
        if not self._authorized():
            self._send(403, {"ok": False, "error": {"code": "BAD_REQUEST", "message": "forbidden"}})
            return
        if self.path != "/call":
            self._send(404, {"ok": False, "error": {"code": "NOT_FOUND", "message": f"no route {self.path}"}})
            return
        try:
            request = self._body()
            if not isinstance(request, dict):
                raise ValueError("request body must be a JSON object")
            name = str(request.get("name") or "")
            params = request.get("params") or {}
            if not isinstance(params, dict):
                raise ValueError("params must be an object")
        except (ValueError, json.JSONDecodeError) as exc:
            self._send(400, {"ok": False, "error": {"code": "BAD_REQUEST", "message": str(exc)}})
            return
        answer = self.server.dispatch(name, params)
        self._send(200, answer)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, controller: Controller, token: str):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.controller = controller
        self.token = token
        self._dispatcher = _Dispatcher(controller)   # created in the GUI thread
        self._lock = threading.Lock()               # one call at a time

    def dispatch(self, name: str, params: dict) -> dict:
        """Marshal one call into the GUI thread and wait for its answer."""
        controller = self.controller
        if not controller.enabled:
            from ..i18n import tr
            return {"ok": False, "state": {},
                    "error": {"code": "MCP_DISABLED_IN_APP",
                              "message": tr("Откройте панель MCP в PzKpfw и включите "
                                            "«Разрешить управление»")},
                    "text": "MCP_DISABLED_IN_APP: control is disabled in the application"}
        controller.client_last_seen = time.time()
        tool = controller.tools.get(name)
        # A destructive tool may wait for the human confirmation dialog (up to
        # CONFIRM_TIMEOUT); the worker must not time out before that dialog does.
        timeout = _effective_timeout(tool) + DISPATCH_MARGIN
        future: Future = Future()
        with self._lock:
            self._dispatcher.call.emit({"name": name, "params": params, "future": future})
            try:
                return future.result(timeout=timeout)
            except FutureTimeout:
                return {"ok": False, "state": {},
                        "error": {"code": "TIMEOUT",
                                  "message": f"{name} did not finish within {timeout:.0f} s"},
                        "text": f"TIMEOUT: {name} did not finish in time"}
            except Exception as exc:  # noqa: BLE001 - structured answer for the client
                return {"ok": False, "state": {},
                        "error": {"code": "INTERNAL", "message": f"{type(exc).__name__}: {exc}"},
                        "text": f"INTERNAL: {type(exc).__name__}: {exc}"}


class McpServer:
    """The app-side lifecycle: start/stop the server, keep the discovery file fresh."""

    def __init__(self, window, controller: Controller | None = None):
        self.window = window
        self.controller = controller if controller is not None else Controller(window)
        self.server: _Server | None = None
        self.token = ""
        self.port = 0

    # ---- state ------------------------------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self.controller.enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self.controller.enabled = bool(value)

    @property
    def running(self) -> bool:
        return self.server is not None

    @property
    def client_connected(self) -> bool:
        return self.controller.client_connected

    # ---- lifecycle ------------------------------------------------------------------------------------
    def start(self) -> dict:
        """Listen on a random port and write the discovery file. Called from the GUI thread."""
        if self.server is not None:
            return {"port": self.port, "token": self.token}
        self.token = secrets.token_urlsafe(24)
        self.server = _Server(self.controller, self.token)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, name="pzkpfw-mcp", daemon=True)
        thread.start()
        # Our own discovery file first: a proxy looking for us must not conclude
        # the instance is dead while the cleanup below runs.
        self._write_discovery()
        self._cleanup_stale_discovery()
        return {"port": self.port, "token": self.token}

    def stop(self) -> None:
        """Stop listening and remove the discovery file.

        The panel's «Отключить» does NOT call this: it gates every call with
        MCP_DISABLED_IN_APP instead, so the stdio proxy never spawns a second
        application while a client session is alive. stop() runs when the module
        unloads or the application closes."""
        if self.server is None:
            return
        self.server.shutdown()
        self.server.server_close()
        self.server = None
        self._remove_discovery()

    # ---- discovery file -----------------------------------------------------------------------------------
    @property
    def discovery_path(self):
        return data_dir() / f"{DISCOVERY_PREFIX}{os.getpid()}.json"

    def _write_discovery(self) -> None:
        payload = {"app": "PzKpfw", "version": __version__, "pid": os.getpid(),
                   "host": "127.0.0.1", "port": self.port, "token": self.token,
                   "enabled": self.controller.enabled}
        try:
            folder = data_dir()
            folder.mkdir(parents=True, exist_ok=True)
            # The file carries a bearer token: write it owner-only on POSIX.
            fd = os.open(self.discovery_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False))
        except OSError:
            pass

    def _remove_discovery(self) -> None:
        try:
            self.discovery_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _cleanup_stale_discovery(self) -> None:
        """Remove discovery files of instances that are no longer listening (crashed
        runs), so the stdio proxy does not ping dead ports one by one. A live
        instance accepts a TCP connect on its port, so its file is kept."""
        import socket
        try:
            paths = list(data_dir().glob(f"{DISCOVERY_PREFIX}*.json"))
        except OSError:
            return
        for path in paths:
            if path == self.discovery_path:
                continue
            alive = False
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                host, port = data.get("host"), int(data.get("port") or 0)
                if host == "127.0.0.1" and port > 0:
                    with socket.create_connection((host, port), timeout=0.5):
                        alive = True
            except (OSError, ValueError, TypeError):
                alive = False
            if not alive:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
