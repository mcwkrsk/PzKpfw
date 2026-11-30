"""Storage for secrets such as API keys of modules.

Windows: the user's Credential Manager (Control Panel → Credential Manager →
Windows Credentials, entries named ``PzKpfw/<name>``). The key is encrypted
by Windows for the current user and never written to the program's files.

Other systems (and Windows without the Credential Manager): a file in the
program's data folder readable only by the current user. That is weaker,
so ``backend()`` tells the UI which one is in use.

No Tk here; everything is plain functions so modules and tests can use it.
"""
from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

PREFIX = "PzKpfw/"
_MAX_NAME = 200


class SecretError(RuntimeError):
    pass


def _check_name(name: str) -> str:
    name = str(name)
    if not name or len(name) > _MAX_NAME or any(c in name for c in "\r\n\0"):
        raise SecretError(f"bad secret name: {name!r}")
    return name


# ---- Windows Credential Manager ----------------------------------------------------------------
def _windows_api():
    if sys.platform != "win32" or os.environ.get("PZKPFW_SECRETS") == "file":
        return None
    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:
        return None

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    try:
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    except OSError:
        return None
    PCRED = ctypes.POINTER(CREDENTIAL)
    advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(PCRED)]
    advapi.CredReadW.restype = wintypes.BOOL
    advapi.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
    advapi.CredWriteW.restype = wintypes.BOOL
    advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    advapi.CredDeleteW.restype = wintypes.BOOL
    advapi.CredFree.argtypes = [ctypes.c_void_p]
    advapi.CredFree.restype = None
    return ctypes, CREDENTIAL, PCRED, advapi


CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168


def _win_get(api, name):
    ctypes, CREDENTIAL, PCRED, advapi = api
    pointer = PCRED()
    if not advapi.CredReadW(PREFIX + name, CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
        error = ctypes.get_last_error()
        if error == ERROR_NOT_FOUND:
            return None
        raise SecretError(f"Credential Manager read failed ({error})")
    try:
        cred = pointer.contents
        blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
        return blob.decode("utf-16-le")
    finally:
        advapi.CredFree(pointer)


def _win_set(api, name, value):
    ctypes, CREDENTIAL, PCRED, advapi = api
    data = value.encode("utf-16-le")
    if len(data) > 2560:
        raise SecretError("secret is too long for the Credential Manager")
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data) if data else None
    cred = CREDENTIAL()
    cred.Type = CRED_TYPE_GENERIC
    cred.TargetName = PREFIX + name
    cred.Comment = "PzKpfw"
    cred.CredentialBlobSize = len(data)
    cred.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)) if buffer is not None else None
    cred.Persist = CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = "PzKpfw"
    if not advapi.CredWriteW(ctypes.byref(cred), 0):
        raise SecretError(f"Credential Manager write failed ({ctypes.get_last_error()})")


def _win_delete(api, name):
    ctypes, _CREDENTIAL, _PCRED, advapi = api
    if not advapi.CredDeleteW(PREFIX + name, CRED_TYPE_GENERIC, 0):
        error = ctypes.get_last_error()
        if error != ERROR_NOT_FOUND:
            raise SecretError(f"Credential Manager delete failed ({error})")


# ---- file fallback ------------------------------------------------------------------------------
def _file_path() -> Path:
    from .installation import data_dir
    return data_dir() / "secrets.json"


def _file_load() -> dict:
    try:
        data = json.loads(_file_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _file_save(data: dict) -> None:
    path = _file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    # Created with owner-only permissions before anything is written to it.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _encode(value: str) -> str:
    # Not encryption: only keeps the key from being readable at a glance.
    return base64.b64encode(value.encode("utf-8")).decode("ascii")


def _decode(value: str) -> str:
    return base64.b64decode(value.encode("ascii")).decode("utf-8")


# ---- public API ---------------------------------------------------------------------------------
def backend() -> str:
    """'windows' (Credential Manager) or 'file'."""
    return "windows" if _windows_api() is not None else "file"


def get_secret(name: str) -> str | None:
    name = _check_name(name)
    api = _windows_api()
    if api is not None:
        return _win_get(api, name)
    raw = _file_load().get(name)
    try:
        return _decode(raw) if isinstance(raw, str) else None
    except (ValueError, UnicodeDecodeError):
        return None


def set_secret(name: str, value: str) -> None:
    name = _check_name(name)
    value = str(value)
    if not value:
        delete_secret(name)
        return
    api = _windows_api()
    if api is not None:
        _win_set(api, name, value)
        return
    data = _file_load()
    data[name] = _encode(value)
    _file_save(data)


def delete_secret(name: str) -> None:
    name = _check_name(name)
    api = _windows_api()
    if api is not None:
        _win_delete(api, name)
        return
    data = _file_load()
    if data.pop(name, None) is not None:
        _file_save(data)


def mask(value: str | None) -> str:
    """'sk-ant-…a1b2' style preview for the UI; never the whole key."""
    if not value:
        return ""
    value = value.strip()
    if len(value) <= 8:
        return "•" * len(value)
    return value[:6] + "…" + value[-4:]
