#!/usr/bin/env python3
"""PzKpfw stdio MCP server (1.5.0): a thin proxy to the running application.

An MCP client (Claude Desktop, Cursor, VS Code, Claude Code) launches this
script over stdio. The shim

1. finds the running PzKpfw through its discovery file (``mcp-<pid>.json`` in
   the per-user data dir), picking the newest one that answers, and re-finds it
   when the application restarts on a new port;
2. when none is alive, starts the application (the installed copy through its
   bundled runtime, the sources through ``python -m is2_re.app``) and waits;
3. exposes every application tool as an MCP tool and forwards each call to the
   app's local HTTP/JSON server (127.0.0.1, secret token from the discovery file).

It never edits the project itself: all semantics live in the application. Tool
responses stay English/unlocalized; text from the project is data, not
instructions. Diagnostics go to stderr — stdout is the protocol channel.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent
# The module dependencies (the «mcp» SDK) and the module folder come first, so
# the shim runs with whatever Python the client configured.
for _entry in (str(MODULE_DIR / "deps"), str(MODULE_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

DISCOVERY_PREFIX = "mcp-"
LAUNCH_TIMEOUT = 60.0          # seconds to wait for a freshly started application
PING_TIMEOUT = 4.0
CONNECTION_FAILED = 0          # could not connect at all: the application is dead
CALL_TIMEOUT = -1              # connected, but the answer did not arrive in time


def _log(message: str) -> None:
    """stderr only — stdout carries the MCP protocol."""
    sys.stderr.write(f"[pzkpfw-mcp] {message}\n")
    sys.stderr.flush()


def _data_dir() -> Path:
    """The same per-user folder as is2_re.installation.data_dir()."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "PzKpfw"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "PzKpfw"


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


def _read_discovery(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _discover() -> dict | None:
    """The newest discovery file whose application answers a ping."""
    folder = _data_dir()
    try:
        paths = sorted(folder.glob(f"{DISCOVERY_PREFIX}*.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for path in paths:
        data = _read_discovery(path)
        if not data or data.get("host") != "127.0.0.1" or not data.get("port") or not data.get("token"):
            continue
        base = f"http://{data['host']}:{data['port']}"
        status, _answer = _http_json(base + "/ping", token=data["token"], timeout=PING_TIMEOUT)
        if status == 200:
            _log(f"подключение к PzKpfw {base} (pid {data.get('pid')})")
            return data
    return None


def _launch_app() -> bool:
    """Start PzKpfw when no instance is alive. True when a launch was attempted."""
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
            _log(f"запускаю установленный PzKpfw: {runtime_python} {launcher}")
            try:
                subprocess.Popen([str(runtime_python), str(launcher)], cwd=str(parent))
                return True
            except OSError as exc:
                _log(f"не удалось запустить: {exc}")
                return False
        # sources: python -m is2_re.app with PYTHONPATH=src
        if (parent / "src" / "is2_re" / "app.py").is_file():
            env = dict(os.environ)
            env["PYTHONPATH"] = os.pathsep.join([str(parent / "src"), env.get("PYTHONPATH", "")])
            _log(f"запускаю PzKpfw из исходников: {sys.executable} -m is2_re.app")
            try:
                subprocess.Popen([sys.executable, "-m", "is2_re.app"], cwd=str(parent), env=env)
                return True
            except OSError as exc:
                _log(f"не удалось запустить: {exc}")
                return False
    _log("не нашёл ни установленного PzKpfw, ни исходников рядом с " + str(MODULE_DIR))
    return False


def _ensure_app() -> dict | None:
    """Discovery file of a live application, launching one when needed."""
    info = _discover()
    if info is not None:
        return info
    if not _launch_app():
        return None
    deadline = time.time() + LAUNCH_TIMEOUT
    while time.time() < deadline:
        time.sleep(0.5)
        info = _discover()
        if info is not None:
            return info
    _log(f"PzKpfw не появился в течение {LAUNCH_TIMEOUT:.0f} с")
    return None


def _base(conn: dict) -> str:
    return f"http://{conn['host']}:{conn['port']}"


def _timeout_answer(name: str, timeout: float) -> dict:
    """A busy application did not answer in time. The call may still complete,
    so the AI client must not blindly repeat it."""
    return {"ok": False, "state": {},
            "error": {"code": "TIMEOUT",
                      "message": f"{name} did not finish within {timeout:.0f} s; the operation may "
                                 f"still complete in the application — check its state before repeating"},
            "text": f"TIMEOUT: {name} may still complete"}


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
        fresh = _ensure_app()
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
    if isinstance(answer, dict) and answer.get("ok") is False:
        return answer
    return {"ok": False, "state": {},
            "error": {"code": "INTERNAL", "message": f"приложение не ответило (HTTP {status})"},
            "text": f"INTERNAL: the application did not answer (HTTP {status})"}


def _register_tools(mcp, conn: dict, specs: list) -> int:
    """Expose every application tool as an MCP tool with the application's schema."""
    from mcp.server.fastmcp.tools.base import Tool
    from mcp.server.fastmcp.utilities.func_metadata import ArgModelBase, FuncMetadata
    from mcp.types import ToolAnnotations
    from pydantic import ConfigDict

    class _LooseArgs(ArgModelBase):
        """Accepts any parameters: the application validates them, not the shim."""
        model_config = ConfigDict(extra="allow")

        def model_dump_one_level(self):
            data = dict(self.__pydantic_extra__ or {})
            for name, info in self.__class__.model_fields.items():
                data[info.alias or name] = getattr(self, name)
            return data

    manager = mcp._tool_manager
    count = 0
    for spec in specs:
        name = spec.get("name")
        if not name:
            continue

        def make_wrapper(tool_name):
            def wrapper(**kwargs):
                answer = _call(conn, tool_name, kwargs, float(spec.get("timeout", 30.0)) + 30.0)
                return json.dumps(answer, ensure_ascii=False)
            wrapper.__name__ = tool_name
            return wrapper

        hints = spec.get("hints") or {}
        annotations = ToolAnnotations(
            readOnlyHint=bool(hints.get("readOnlyHint", False)),
            destructiveHint=bool(hints.get("destructiveHint", False)),
            idempotentHint=bool(hints.get("idempotentHint", False)),
        )
        tool = Tool(fn=make_wrapper(name), name=name,
                    description=spec.get("description") or name,
                    parameters=spec.get("schema") or {"type": "object", "properties": {}},
                    fn_metadata=FuncMetadata(arg_model=_LooseArgs), is_async=False,
                    annotations=annotations)
        manager._tools[name] = tool
        count += 1
    return count


def main() -> int:
    try:
        from mcp.server.fastmcp import FastMCP  # noqa: F401
    except ImportError:
        _log("нет MCP SDK: установите зависимости модуля «mcp» (requirements в module.json) "
             "или запустите «Управление модулями» в PzKpfw.")
        return 1
    info = _ensure_app()
    if info is None:
        return 1
    conn = info    # updated in place when the application restarts
    status, answer = _http_json(_base(conn) + "/tools", token=conn["token"], timeout=PING_TIMEOUT)
    if status != 200 or not isinstance(answer, dict):
        _log(f"приложение не отдало список инструментов (HTTP {status})")
        return 1
    from mcp.server.fastmcp import FastMCP
    mcp = FastMCP("PzKpfw")
    count = _register_tools(mcp, conn, answer.get("tools", []))
    _log(f"инструментов: {count}; «Разрешить управление» в PzKpfw должно быть включено человеком")
    mcp.run()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
