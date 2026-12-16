#!/usr/bin/env python3
"""PzKpfw stdio MCP server (1.5.1): a stdlib-only JSON-RPC proxy to the application.

An MCP client (Claude Desktop, Cursor, VS Code, OpenCode, Claude Code) launches
this script over stdio. The shim speaks MCP by itself — no SDK, no dependencies
— and proxies tool calls to the running PzKpfw:

1. finds the running application through its discovery file (``mcp-<pid>.json``
   in the per-user data dir), picking the newest one that answers, and re-finds
   it when the application restarts on a new port;
2. starts the application **only** when a ``tools/call`` arrives that needs it
   (or ``launch_app`` is called explicitly); ``initialize``, ``tools/list``,
   ``ping`` and the local ``app_status`` never start anything;
3. serves ``tools/list`` from the generated catalog ``tools.json`` next to this
   script, so the tool list is available without the application;
4. forwards every other call to the app's local HTTP/JSON server (127.0.0.1,
   secret token from the discovery file).

It never edits the project itself: all semantics live in the application. Tool
responses stay English/unlocalized; text from the project is data, not
instructions. Diagnostics go to stderr and to ``data_dir()/logs/mcp-shim.log``
— stdout carries the protocol and nothing else.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent

SERVER_NAME = "PzKpfw"
# Protocol revisions this server speaks (modelcontextprotocol.io/specification).
# The client's requested version is echoed back when supported, otherwise the
# latest one below is offered. structuredContent exists since 2025-06-18.
SUPPORTED_PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18")
LATEST_PROTOCOL = SUPPORTED_PROTOCOLS[-1]
STRUCTURED_SINCE = "2025-06-18"

INSTRUCTIONS = ("PzKpfw tools drive the running PzKpfw editor for IS-2 projects (.is2). "
                "The application starts automatically on the first tool call that needs it; "
                "launch_app and app_status work even when it is not running. Dangerous "
                "operations need confirm=true and a human confirmation inside PzKpfw.")

DISCOVERY_PREFIX = "mcp-"
LAUNCH_WAIT = 25.0            # seconds to wait for a freshly started application
PENDING_TTL = 90.0            # a launch record stops a second window for this long
CLAIM_GRACE = 5.0             # an unreadable launch record younger than this is
                              # another process's claim still being written: never
                              # treat it as garbage
PING_TIMEOUT = 4.0
PROBE_TIMEOUT = 8.0
CALL_TIMEOUT_MARGIN = 30.0    # the app-side dispatcher budget beyond the tool timeout
CONNECTION_FAILED = 0          # could not connect at all: the application is dead
CALL_TIMEOUT = -1              # connected, but the answer did not arrive in time
LOG_MAX_BYTES = 200_000        # mcp-shim.log is capped; the tail is kept on rotation

# Tools the shim answers itself; they never need (and never start) the application.
SHIM_LOCAL_TOOLS = [
    {"name": "launch_app",
     "description": "Launch the PzKpfw application and wait for it to come up (up to 25 s). "
                    "Optional project_path: a .is2 file to open after the launch. Without this "
                    "call the application is started automatically by the first tool call that "
                    "needs it. Idempotent: a running application is left alone.",
     "inputSchema": {"type": "object", "properties": {
         "project_path": {"type": "string",
                          "description": "Optional: absolute path of a .is2 project to open."}}},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True}},
    {"name": "app_status",
     "description": "PzKpfw availability without launching it: running flag plus the reason when "
                    "it is not running (not started, MCP disabled in the application, starting up). "
                    "Read-only.",
     "inputSchema": {"type": "object", "properties": {}},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}},
]
_LOCAL_TOOL_NAMES = {tool["name"] for tool in SHIM_LOCAL_TOOLS}


# ---- diagnostics --------------------------------------------------------------------------------------

_LOG_LOCK = threading.Lock()


def _log(message: str) -> None:
    """stderr plus data_dir()/logs/mcp-shim.log — stdout carries the MCP protocol."""
    line = f"[pzkpfw-mcp {time.strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    with _LOG_LOCK:
        try:
            sys.stderr.write(line + "\n")
            sys.stderr.flush()
        except Exception:  # noqa: BLE001 - a closed stderr must not kill the server
            pass
        try:
            folder = _data_dir() / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "mcp-shim.log"
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            if size > LOG_MAX_BYTES:
                try:
                    tail = path.read_bytes()[-(LOG_MAX_BYTES // 2):]
                    path.write_bytes(b"[... mcp-shim.log rotated ...]\n" + tail)
                except OSError:
                    pass
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass


def _data_dir() -> Path:
    """The same per-user folder as is2_re.installation.data_dir()."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "PzKpfw"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "PzKpfw"


def _server_version() -> str:
    try:
        data = json.loads((MODULE_DIR / "module.json").read_text(encoding="utf-8"))
        version = data.get("version")
        if isinstance(version, str) and version:
            return version
    except (OSError, ValueError):
        pass
    return "1.5.1"


# ---- HTTP to the application --------------------------------------------------------------------------


def _http_json(url: str, *, token: str = "", body: dict | None = None, timeout: float = 30.0):
    """One request to the application; returns (status, parsed-json-or-None)."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET")
    if token:
        request.add_header("X-PzKpfw-Token", token)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
            try:
                return response.status, json.loads(raw)
            except ValueError:
                return response.status, None
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", "replace")
        finally:
            exc.close()
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, None
    except TimeoutError:       # socket.timeout is TimeoutError (py>=3.10): the app is busy
        return CALL_TIMEOUT, None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            return CALL_TIMEOUT, None
        return CONNECTION_FAILED, None
    except (OSError, urllib.error.URLError):
        return CONNECTION_FAILED, None


def _base(conn: dict) -> str:
    return f"http://{conn['host']}:{conn['port']}"


# ---- discovery and stale records ------------------------------------------------------------------------


def _read_discovery(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _pid_from_name(path: Path) -> int | None:
    """The pid encoded in a discovery file name (mcp-<pid>.json), if any."""
    stem = path.stem
    if not stem.startswith(DISCOVERY_PREFIX):
        return None
    try:
        return int(stem[len(DISCOVERY_PREFIX):])
    except ValueError:
        return None


def _pid_alive(pid) -> bool:
    """True while the process exists. os.kill is unsafe on Windows (it terminates),
    so pid liveness goes through OpenProcess/GetExitCodeProcess there."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.windll.kernel32
            # Without an explicit restype the HANDLE would be truncated to c_int
            # and handles >= 2^31 would look dead (their discovery file would be
            # deleted); wintypes.HANDLE is c_void_p and keeps the full value.
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE,
                                                    ctypes.POINTER(wintypes.DWORD))
            handle = kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                # ERROR_ACCESS_DENIED (5) means the process EXISTS (protected
                # or higher integrity); any other failure (e.g. invalid
                # parameter for a pid that never existed) means dead.
                return kernel32.GetLastError() == 5
            try:
                code = wintypes.DWORD()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                # STILL_ACTIVE (259) means alive. An API limitation: a process
                # that truly exited with code 259 is indistinguishable from a
                # live one, so its records survive until the next TTL cleanup.
                # Accepted — the ТЗ itself prescribes OpenProcess/GetExitCodeProcess.
                return code.value == 259
            finally:
                kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001 - an error here must not look like a live process
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _discover() -> dict | None:
    """The newest discovery file whose application answers a ping.

    Files of processes that no longer exist are removed, so dead records do not
    accumulate and every call does not ping dead ports one by one."""
    folder = _data_dir()
    try:
        paths = list(folder.glob(f"{DISCOVERY_PREFIX}*.json"))
    except OSError:
        return None

    def _mtime(path: Path) -> float:
        # A concurrent cleanup may remove a file between the glob and this
        # stat: sort such a file last instead of losing the whole discovery.
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    paths.sort(key=_mtime, reverse=True)
    for path in paths:
        data = _read_discovery(path)
        if not data or data.get("host") != "127.0.0.1" or not data.get("port") or not data.get("token"):
            # Broken record (unparseable — e.g. truncated mid-write — or missing
            # host/port/token): remove it when its process is gone so junk does
            # not accumulate. An unparseable file carries no pid of its own:
            # fall back to the pid encoded in the file name (mcp-<pid>.json).
            pid = data.get("pid") if data else _pid_from_name(path)
            if isinstance(pid, int) and not _pid_alive(pid):
                try:
                    path.unlink()
                except OSError:
                    pass
            continue
        if not _pid_alive(data.get("pid")):
            try:
                path.unlink()
            except OSError:
                pass
            continue
        base = f"http://{data['host']}:{data['port']}"
        status, _answer = _http_json(base + "/ping", token=data["token"], timeout=PING_TIMEOUT)
        if status == 200:
            _log(f"подключение к PzKpfw {base} (pid {data.get('pid')})")
            return data
    return None


# ---- launching (only from tools/call or launch_app; never at startup) -----------------------------------


def _pending_path() -> Path:
    return _data_dir() / "launch.pending"


def _read_pending() -> dict | None:
    """The launch record of a process started by an earlier call, or None."""
    path = _pending_path()
    data = _read_discovery(path)
    if data is None:
        # Unreadable garbage: drop it so a later claim can succeed — but never
        # a very young file: that is another process's claim still being
        # written (the atomic link claim makes this nearly impossible, the
        # grace period is the guard for the fallback path).
        try:
            age = time.time() - path.stat().st_mtime
            if age > CLAIM_GRACE and _read_discovery(path) is None:
                path.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    pid, at = data.get("pid"), data.get("at")
    stale = (not isinstance(pid, int) or not isinstance(at, (int, float))
             or time.time() - float(at) > PENDING_TTL or not _pid_alive(pid))
    if stale:
        _clear_stale_pending(data)
        return None
    return data


def _clear_stale_pending(data: dict) -> None:
    """Delete a stale record only while it is still the same record: a
    concurrent shim may have claimed a fresh one in the meantime.
    The read-compare-unlink sequence cannot be atomic — the OS offers no
    compare-and-swap for files: a fresh claim created in the microsecond
    window between the compare and the unlink could still be removed.
    Accepted residual risk (the worst outcome is one rare duplicate window);
    a fresh claim is normally still being written (os.link) at compare time."""
    try:
        if _read_discovery(_pending_path()) == data:
            _pending_path().unlink(missing_ok=True)
    except OSError:
        pass


def _write_pending(pid: int, project_path: str | None) -> None:
    """(Re)write the launch record after the spawn: the real pid replaces the
    claimer's own pid so concurrent shims watch the application, not the shim.
    Written via a temp file + os.replace so a concurrent reader never sees a
    half-written record."""
    payload = {"app": SERVER_NAME, "pid": int(pid), "at": time.time()}
    if project_path:
        payload["project_path"] = str(project_path)
    try:
        folder = _data_dir()
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / f"launch.pending.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, _pending_path())
    except OSError:
        pass


def _sweep_pending_temps(folder: Path) -> None:
    """Remove temp files orphaned by a shim killed mid-claim: a legitimate
    temp file lives for milliseconds, so anything minutes old is junk that
    would otherwise never be scanned (the globbers look at mcp-*.json only)."""
    try:
        for tmp in folder.glob("launch.pending.*.tmp"):
            try:
                if time.time() - tmp.stat().st_mtime > 300:
                    tmp.unlink()
            except OSError:
                pass
    except OSError:
        pass


def _claim_pending(project_path: str | None) -> bool:
    """Claim the launch record atomically — two shims, one window.

    Each MCP client runs its own shim process, so the record must be claimed
    exclusively: the winner writes its own (alive) pid first and replaces it
    with the spawned application's pid; a loser sees a valid claim and waits
    for the launch instead of spawning. The record is created with a hard
    link from a fully written temp file, so it never appears half-written
    (os.link fails with FileExistsError on both Windows and POSIX).
    Returns False when another process already holds the record."""
    try:
        folder = _data_dir()
        folder.mkdir(parents=True, exist_ok=True)
        _sweep_pending_temps(folder)
        payload = {"app": SERVER_NAME, "pid": os.getpid(), "at": time.time()}
        if project_path:
            payload["project_path"] = str(project_path)
        tmp = folder / f"launch.pending.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        try:
            os.link(tmp, _pending_path())
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return True
    except FileExistsError:
        return False
    except OSError:
        # Hard links may be unavailable on some filesystems: fall back to
        # exclusive creation (the empty-file window is then guarded by the
        # mtime grace in _read_pending).
        try:
            with open(_pending_path(), "x", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False))
            return True
        except FileExistsError:
            return False
        except OSError:
            return True      # the record cannot be guarded safely: proceed without it


def _clear_pending() -> None:
    try:
        _pending_path().unlink(missing_ok=True)
    except OSError:
        pass


def _launch_command():
    """(argv, cwd, extra-env) that starts PzKpfw, or None when nothing was found.

    PZKPFW_LAUNCH_CMD (a service variable, documented as such) replaces the whole
    command with its JSON argv list — the test harness points it at a stand-in
    launcher. Otherwise the installed copy is searched (pzkpfw.pyw +
    runtime\\pythonw.exe), then the sources next to the module."""
    override = os.environ.get("PZKPFW_LAUNCH_CMD")
    if override:
        try:
            argv = json.loads(override)
        except ValueError:
            _log("PZKPFW_LAUNCH_CMD: не JSON-список аргументов — игнорирую")
            return None
        if isinstance(argv, list) and argv and all(isinstance(item, str) and item for item in argv):
            return [str(item) for item in argv], None, None
        _log("PZKPFW_LAUNCH_CMD: ожидался непустой список строк — игнорирую")
        return None
    roots = [MODULE_DIR, *MODULE_DIR.parents]
    # Installed modules live in the data dir, not next to the application: also
    # check the documented default install location (%LOCALAPPDATA%\Programs\PzKpfw).
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            roots.append(Path(local) / "Programs" / "PzKpfw")
    for parent in roots:
        # installed copy: runtime\pythonw.exe pzkpfw.pyw
        launcher = parent / "pzkpfw.pyw"
        runtime_python = parent / "runtime" / "pythonw.exe"
        if not runtime_python.is_file():
            runtime_python = parent / "runtime" / "python.exe"
        if launcher.is_file() and runtime_python.is_file():
            return [str(runtime_python), str(launcher)], str(parent), None
        # sources: python -m is2_re.app with PYTHONPATH=src
        if (parent / "src" / "is2_re" / "app.py").is_file():
            env = {"PYTHONPATH": os.pathsep.join([str(parent / "src"), os.environ.get("PYTHONPATH", "")])}
            return [sys.executable, "-m", "is2_re.app"], str(parent), env
    return None


def _spawn(argv: list, cwd: str | None, env: dict | None):
    """Start the application detached: it must survive the shim and the client's
    process tree ending. Returns the Popen or None."""
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
              "stderr": subprocess.DEVNULL, "close_fds": True}
    if cwd:
        kwargs["cwd"] = cwd
    if env:
        merged = dict(os.environ)
        merged.update(env)
        kwargs["env"] = merged
    if os.name == "nt":
        kwargs["creationflags"] = (getattr(subprocess, "DETACHED_PROCESS", 0)
                                   | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    try:
        return subprocess.Popen(argv, **kwargs)
    except OSError as exc:
        _log(f"не удалось запустить {argv[0]!r}: {exc}")
        return None


def _wait_for_app(deadline: float) -> dict | None:
    while time.time() < deadline:
        info = _discover()
        if info is not None:
            return info
        time.sleep(0.5)
    return _discover()


def _retry_after(pending: dict | None) -> int:
    """Seconds after which another attempt is worth making."""
    if pending is not None:
        remaining = float(pending["at"]) + PENDING_TTL - time.time()
        return max(1, min(30, int(remaining)))
    return 10


def _ensure_app(project_path: str | None = None):
    """(conn, failure): a live application, or the structured reason there is none.

    Never called at startup — only from tools/call forwarding and launch_app.
    A fresh launch record (launch.pending) stops a second window: a concurrent or
    repeated call waits for the launch already in flight instead of spawning."""
    info = _discover()
    if info is not None:
        return info, None
    pending = _read_pending()
    if pending is not None:
        deadline = float(pending["at"]) + LAUNCH_WAIT
        info = _wait_for_app(max(deadline, time.time()))
        if info is not None:
            _clear_pending()
            return info, None
        return None, {"code": "APP_STARTING",
                      "message": "PzKpfw запускается, но ещё не открыл сервер; повторите вызов",
                      "retry_after": _retry_after(pending)}
    command = _launch_command()
    if command is None:
        return None, {"code": "APP_NOT_RUNNING",
                      "message": "PzKpfw не найден: программа не установлена и не запущена. "
                                 "Откройте PzKpfw вручную (ярлык или инсталлятор) и повторите вызов, "
                                 "либо вызовите launch_app с путём к программе."}
    argv, cwd, env = command
    if project_path:
        argv = [*argv, str(project_path)]
    claimed = _claim_pending(project_path)
    pending = None
    if not claimed:
        # Another shim (another MCP client) is launching right now: wait for
        # the launch already in flight instead of opening a second window.
        pending = _read_pending()
        if pending is None:
            # The record vanished between the failed claim and this read (a
            # stale claim was just cleared): try to claim once more.
            claimed = _claim_pending(project_path)
            if not claimed:
                pending = _read_pending()
    if pending is not None:
        deadline = float(pending["at"]) + LAUNCH_WAIT
        info = _wait_for_app(max(deadline, time.time()))
        if info is not None:
            _clear_pending()
            return info, None
        return None, {"code": "APP_STARTING",
                      "message": "PzKpfw запускается, но ещё не открыл сервер; повторите вызов",
                      "retry_after": _retry_after(pending)}
    if not claimed:
        # Both claims failed. Either a stale record was just cleared (nobody
        # is launching: safe to spawn after a final look) or another process
        # is claiming right now (a young unreadable record on the fallback
        # path): spawning then risks a second window, so answer APP_STARTING.
        try:
            young = time.time() - _pending_path().stat().st_mtime <= CLAIM_GRACE
        except OSError:
            young = False
        if young:
            return None, {"code": "APP_STARTING",
                          "message": "PzKpfw запускается, но ещё не открыл сервер; повторите вызов",
                          "retry_after": _retry_after(_read_pending())}
    # Final look before spawning: a concurrent shim may have finished its
    # launch and cleared the record between our last discovery and now —
    # spawning then would open a second window (ТЗ §2).
    info = _discover()
    if info is not None:
        if claimed:
            _clear_pending()
        return info, None
    process = _spawn(argv, cwd, env)
    if process is None:
        _clear_pending()
        return None, {"code": "APP_NOT_RUNNING",
                      "message": "PzKpfw не удалось запустить: проверьте, что программа установлена, "
                                 "и повторите вызов."}
    _log(f"запускаю PzKpfw (pid {process.pid}): {argv[0]}")
    _write_pending(process.pid, project_path)   # the real pid replaces the claim
    info = _wait_for_app(time.time() + LAUNCH_WAIT)
    if info is not None:
        _clear_pending()
        return info, None
    return None, {"code": "APP_STARTING",
                  "message": f"PzKpfw запускается, но не открыл сервер за {LAUNCH_WAIT:.0f} с; "
                             "повторите вызов",
                  "retry_after": _retry_after(_read_pending())}


# ---- forwarding ------------------------------------------------------------------------------------------


def _timeout_answer(name: str, timeout: float) -> dict:
    """A busy application did not answer in time. The call may still complete,
    so the AI client must not blindly repeat it."""
    return {"ok": False, "state": {},
            "error": {"code": "TIMEOUT",
                      "message": f"{name} did not finish within {timeout:.0f} s; the operation may "
                                 f"still complete in the application — check its state before repeating"},
            "text": f"TIMEOUT: {name} may still complete"}


def _failure_answer(failure: dict) -> dict:
    """APP_STARTING / APP_NOT_RUNNING as a structured application-style answer."""
    code = failure.get("code") or "APP_NOT_RUNNING"
    message = failure.get("message") or ""
    answer = {"ok": False, "state": {},
              "error": {"code": code, "message": message},
              "text": f"{code}: {message}"}
    if failure.get("retry_after") is not None:
        answer["error"]["retry_after"] = failure["retry_after"]
        answer["retry_after"] = failure["retry_after"]
    return answer


def _call(conn: dict, name: str, params: dict, timeout: float) -> dict:
    """Forward one tool call; never raises — the AI client gets a structured answer.
    ``conn`` is the discovery info, updated in place.

    Retry policy: a socket timeout means the application is alive but busy (e.g.
    waiting for the human confirmation dialog) — the call may still complete, so
    repeating it would run the tool twice; answer TIMEOUT instead. Only a refused
    connection (the application died) or a 403 (stale token) triggers re-discovery
    and a single retry."""
    status, answer = _http_json(_base(conn) + "/call", token=conn["token"],
                                body={"name": name, "params": params}, timeout=timeout)
    if status == 200 and isinstance(answer, dict):
        return answer
    if status == CALL_TIMEOUT:
        return _timeout_answer(name, timeout)
    if status == CONNECTION_FAILED or status == 403:
        fresh, failure = _ensure_app()
        if fresh is not None:
            if (fresh["port"], fresh["token"]) != (conn["port"], conn["token"]):
                _log(f"PzKpfw перезапущен: {fresh['host']}:{fresh['port']} (pid {fresh.get('pid')})")
            conn.update(fresh)
            status, answer = _http_json(_base(conn) + "/call", token=conn["token"],
                                        body={"name": name, "params": params}, timeout=timeout)
            if status == 200 and isinstance(answer, dict):
                return answer
            if status == CALL_TIMEOUT:
                return _timeout_answer(name, timeout)
            if status == CONNECTION_FAILED or status == 403:
                # The application died between the re-discovery and this retry.
                return {"ok": False, "state": {},
                        "error": {"code": "APP_NOT_RUNNING",
                                  "message": "PzKpfw закрылся во время вызова; повторите вызов"},
                        "text": "APP_NOT_RUNNING: PzKpfw closed during the call"}
        else:
            return _failure_answer(failure)
    if isinstance(answer, dict) and answer.get("ok") is False:
        return answer
    return {"ok": False, "state": {},
            "error": {"code": "INTERNAL", "message": f"приложение не ответило (HTTP {status})"},
            "text": f"INTERNAL: the application did not answer (HTTP {status})"}


# ---- the tool catalog (tools.json, generated by tools/build_mcp_catalog.py) ------------------------------

_CATALOG_LOCK = threading.Lock()
_CATALOG: dict | None = None
_CATALOG_MTIME = None


def _load_catalog() -> dict | None:
    global _CATALOG, _CATALOG_MTIME
    path = MODULE_DIR / "tools.json"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    with _CATALOG_LOCK:
        if _CATALOG is not None and mtime == _CATALOG_MTIME:
            return _CATALOG
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            _log(f"tools.json нечитаем: {exc}")
            return None
        if not isinstance(data, dict) or not isinstance(data.get("tools"), list):
            _log("tools.json: нет списка tools")
            return None
        _CATALOG, _CATALOG_MTIME = data, mtime
        return data


def _tool_timeout(name: str) -> float:
    catalog = _load_catalog() or {}
    settings = catalog.get("settings") or {}
    entry = settings.get(name)
    if isinstance(entry, dict) and isinstance(entry.get("timeout"), (int, float)):
        return float(entry["timeout"])
    return 30.0


# ---- local tools -------------------------------------------------------------------------------------------


def _tool_app_status(state, arguments: dict) -> dict:
    """Local app_status: never launches the application."""
    info = _discover()
    if info is None:
        pending = _read_pending()
        if pending is not None:
            retry = _retry_after(pending)
            return {"ok": False, "state": {}, "running": False, "reason": "запускается",
                    "retry_after": retry,
                    "error": {"code": "APP_STARTING", "message": "PzKpfw запускается",
                              "retry_after": retry},
                    "text": "APP_STARTING: PzKpfw is starting"}
        return {"ok": False, "state": {}, "running": False, "reason": "приложение не запущено",
                "error": {"code": "APP_NOT_RUNNING",
                          "message": "PzKpfw не запущено. Вызовите launch_app, чтобы открыть "
                                     "программу, или попросите человека открыть PzKpfw."},
                "text": "APP_NOT_RUNNING: PzKpfw is not running"}
    state.conn = info
    # The application answers: ask it for its own status. A disabled MCP answers
    # MCP_DISABLED_IN_APP without touching the GUI thread.
    status, answer = _http_json(_base(info) + "/call", token=info["token"],
                                body={"name": "app_status", "params": {}}, timeout=PROBE_TIMEOUT)
    if status == 200 and isinstance(answer, dict) and answer.get("ok"):
        data = answer.get("data") or {}
        return {"ok": True, "state": answer.get("state") or {}, "running": True,
                "pid": info.get("pid"),
                "app": {"version": data.get("version"), "pid": data.get("pid"),
                        "project": data.get("project"), "dirty": data.get("dirty"),
                        "mcp": data.get("mcp")},
                "text": "PzKpfw is running"}
    if isinstance(answer, dict):
        error = answer.get("error") or {}
        if error.get("code") == "MCP_DISABLED_IN_APP":
            return {"ok": False, "state": {}, "running": False,
                    "reason": "MCP выключен в приложении",
                    "error": {"code": "MCP_DISABLED_IN_APP",
                              "message": "Откройте панель MCP в PzKpfw и включите "
                                         "«Разрешить управление»"},
                    "text": "MCP_DISABLED_IN_APP: control is disabled in the application"}
        return {"ok": True, "state": {}, "running": True, "pid": info.get("pid"),
                "note": f"приложение отвечает, но app_status не выполнился: {error.get('code')}",
                "text": "PzKpfw is running (status call refused)"}
    if status == CALL_TIMEOUT:
        return {"ok": True, "state": {}, "running": True, "pid": info.get("pid"),
                "note": "приложение отвечает на ping, вызов app_status не успел",
                "text": "PzKpfw is running (busy)"}
    # The ping already went through, so the application is alive whatever the
    # status probe returned: say so instead of blaming a stale discovery file.
    return {"ok": True, "state": {}, "running": True, "pid": info.get("pid"),
            "note": f"приложение отвечает на ping, но app_status не выполнился (HTTP {status})",
            "text": "PzKpfw is running (status call failed)"}


def _tool_launch_app(state, arguments: dict) -> dict:
    """Local launch_app: explicitly starts the application and waits for it."""
    project_path = arguments.get("project_path")
    if project_path is not None and not isinstance(project_path, str):
        return {"ok": False, "state": {},
                "error": {"code": "BAD_REQUEST", "message": "project_path must be a string"},
                "text": "BAD_REQUEST: project_path must be a string"}
    info = _discover()
    if info is not None:
        state.conn = info
        return {"ok": True, "state": {}, "launched": False, "running": True,
                "pid": info.get("pid"), "text": "PzKpfw is already running"}
    already = _read_pending() is not None
    conn, failure = _ensure_app(project_path=project_path)
    if conn is not None:
        state.conn = conn
        return {"ok": True, "state": {}, "launched": not already, "running": True,
                "pid": conn.get("pid"), "text": "PzKpfw is running"}
    answer = _failure_answer(failure)
    answer["launched"] = not already
    answer["running"] = False
    return answer


def _local_tool(name: str, state, arguments: dict) -> dict:
    if name == "app_status":
        return _tool_app_status(state, arguments)
    if name == "launch_app":
        return _tool_launch_app(state, arguments)
    raise KeyError(name)


# ---- JSON-RPC 2.0 over stdio (newline-delimited, UTF-8) ---------------------------------------------------

_OUT_LOCK = threading.Lock()


def _send(payload: dict) -> None:
    line = json.dumps(payload, ensure_ascii=False)
    with _OUT_LOCK:
        try:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
        except (OSError, ValueError):
            _log("stdout закрыт клиентом — прекращаю отправку")


def _send_result(req_id, result: dict) -> None:
    _send({"jsonrpc": "2.0", "id": req_id, "result": result})


def _send_error(req_id, code: int, message: str) -> None:
    _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def _supports_structured(version: str) -> bool:
    return version >= STRUCTURED_SINCE


def _tool_result(req_id, answer: dict, version: str) -> None:
    """One application answer as an MCP CallToolResult: a JSON text block, an
    image block when the answer carries a PNG, structuredContent from 2025-06-18."""
    content = [{"type": "text", "text": json.dumps(answer, ensure_ascii=False)}]
    data = answer.get("data")
    if isinstance(data, dict):
        png = data.get("png_base64")
        if isinstance(png, str) and png:
            content.append({"type": "image", "data": png, "mimeType": "image/png"})
    result = {"content": content, "isError": not answer.get("ok", False)}
    if _supports_structured(version):
        result["structuredContent"] = answer
    _send_result(req_id, result)


def _tool_error_result(req_id, code: str, message: str, version: str = LATEST_PROTOCOL) -> None:
    _tool_result(req_id, {"ok": False, "state": {},
                          "error": {"code": code, "message": message},
                          "text": f"{code}: {message}"}, version)


class _State:
    """Per-connection state of the stdio server."""

    def __init__(self):
        self.protocol_version = LATEST_PROTOCOL
        self.conn: dict | None = None      # discovery info of the live application


def _on_initialize(req_id, params: dict, state: _State) -> None:
    requested = params.get("protocolVersion")
    version = requested if isinstance(requested, str) and requested in SUPPORTED_PROTOCOLS \
        else LATEST_PROTOCOL
    state.protocol_version = version
    _send_result(req_id, {"protocolVersion": version,
                          "capabilities": {"tools": {"listChanged": False}},
                          "serverInfo": {"name": SERVER_NAME, "version": _server_version()},
                          "instructions": INSTRUCTIONS})


def _on_tools_list(req_id) -> None:
    catalog = _load_catalog()
    if catalog is None:
        _send_error(req_id, -32603, "tools catalog (modules/mcp/tools.json) is missing; "
                                    "rebuild it with tools/build_mcp_catalog.py")
        return
    _send_result(req_id, {"tools": catalog["tools"]})


def _forward(state: _State, name: str, arguments: dict) -> dict:
    conn = state.conn
    if conn is None:
        # The first call that needs the application: this is the only place where
        # startup may happen (besides the explicit launch_app tool).
        conn, failure = _ensure_app()
        if conn is None:
            return _failure_answer(failure)
        state.conn = conn
    answer = _call(conn, name, arguments, _tool_timeout(name) + CALL_TIMEOUT_MARGIN)
    if isinstance(answer.get("error"), dict) and \
            answer["error"].get("code") in ("APP_STARTING", "APP_NOT_RUNNING"):
        state.conn = None      # the application is gone; the next call starts over
    return answer


def _handle_tool_call(req_id, params: dict, state: _State) -> None:
    name = params.get("name")
    arguments = params.get("arguments")
    if not isinstance(name, str) or not name:
        _tool_error_result(req_id, "BAD_REQUEST", "tools/call requires a tool name",
                           state.protocol_version)
        return
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        _tool_error_result(req_id, "BAD_REQUEST", "arguments must be an object",
                           state.protocol_version)
        return
    if name in _LOCAL_TOOL_NAMES:
        answer = _local_tool(name, state, arguments)
    else:
        catalog = _load_catalog()
        known = catalog is not None and any(item.get("name") == name
                                            for item in catalog.get("tools", []))
        if not known:
            _tool_error_result(req_id, "NOT_FOUND", f"unknown tool: {name}",
                               state.protocol_version)
            return
        answer = _forward(state, name, arguments)
    _tool_result(req_id, answer, state.protocol_version)


def _dispatch(req_id, method: str, params, state: _State, calls: "queue.Queue") -> None:
    if params is not None and not isinstance(params, dict):
        _send_error(req_id, -32602, "params must be an object")
        return
    params = params or {}
    if method == "initialize":
        _on_initialize(req_id, params, state)
    elif method == "ping":
        _send_result(req_id, {})
    elif method == "tools/list":
        _on_tools_list(req_id)
    elif method == "tools/call":
        # A worker thread runs it, so ping and notifications keep being answered
        # while a long tools/call is in flight.
        calls.put((req_id, params))
    else:
        _send_error(req_id, -32601, f"Method not found: {method}")


def _call_worker(state: _State, calls: "queue.Queue") -> None:
    while True:
        req_id, params = calls.get()
        try:
            _handle_tool_call(req_id, params, state)
        except Exception as exc:  # noqa: BLE001 - the client must get a structured answer
            _log(f"внутренняя ошибка tools/call: {type(exc).__name__}: {exc}")
            try:
                _tool_error_result(req_id, "INTERNAL", f"{type(exc).__name__}: {exc}",
                                   state.protocol_version)
            except Exception:  # noqa: BLE001
                pass


def main() -> int:
    for stream, kwargs in ((sys.stdin, {"encoding": "utf-8"}),
                           (sys.stdout, {"encoding": "utf-8", "newline": "\n"}),
                           (sys.stderr, {"encoding": "utf-8"})):
        try:
            stream.reconfigure(**kwargs)
        except (AttributeError, ValueError):
            pass
    _log(f"PzKpfw MCP shim {_server_version()} (pid {os.getpid()}); приложение "
         "запускается только по первому вызову инструмента")
    state = _State()
    calls: "queue.Queue" = queue.Queue()
    worker = threading.Thread(target=_call_worker, args=(state, calls),
                              name="pzkpfw-mcp-call", daemon=True)
    worker.start()
    try:
        while True:
            try:
                line = sys.stdin.readline()
            except UnicodeDecodeError:
                _log("строка не UTF-8 — пропущена")
                continue
            if not line:
                break                       # EOF: the client closed the connection
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                _log(f"некорректная строка JSON-RPC пропущена ({len(line)} байт)")
                continue
            if not isinstance(message, dict) or not isinstance(message.get("method"), str):
                # The server sends no requests, so a message without a method is
                # either a response to nothing or garbage: skip it silently.
                if isinstance(message, dict) and ("result" in message or "error" in message):
                    continue
                _log("сообщение без поля method — пропущено")
                continue
            method = message["method"]
            if "id" not in message:
                # A notification (notifications/initialized, cancelled, …): no answer.
                continue
            _dispatch(message["id"], method, message.get("params"), state, calls)
    except KeyboardInterrupt:
        return 0
    _log("stdin закрыт — выход")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
