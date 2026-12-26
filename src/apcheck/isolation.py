"""Per-run environment and process ownership for the two built-in drills."""

from __future__ import annotations

import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


class Failure(Exception):
    """Report only a fixed diagnostic code. Never report raw host data."""


def environment(root: Path) -> dict[str, str]:
    keys = "SYSTEMROOT WINDIR SYSTEMDRIVE PROGRAMFILES PROGRAMFILES(X86) PROGRAMDATA COMSPEC PATHEXT OS PROCESSOR_ARCHITECTURE NUMBER_OF_PROCESSORS"
    env = {key: os.environ[key] for key in keys.split() if key in os.environ}
    if os.name == "nt":
        env["PATH"] = str(Path(env["SYSTEMROOT"]) / "System32")
        env["HOMEDRIVE"] = root.drive
        env["HOMEPATH"] = str(root)[len(root.drive) :]
        # Edge can exit successfully before connecting when Windows known
        # folders are absent. Give it a complete synthetic profile.
        for standard in (
            "AppData/LocalLow",
            "Desktop",
            "Downloads",
            "Documents",
            "Music",
            "Pictures",
            "Videos",
        ):
            (root / standard).mkdir(parents=True, mode=0o700)
    else:
        env["PATH"] = os.defpath
        env["LANG"] = "C.UTF-8"
    env.update(HOME=str(root), USERPROFILE=str(root), NO_COLOR="1")
    for key in "CODEX_HOME LOCALAPPDATA APPDATA TEMP TMP TMPDIR XDG_DATA_HOME XDG_CONFIG_HOME XDG_CACHE_HOME XDG_STATE_HOME".split():
        folder = root / {"APPDATA": "AppData/Roaming", "LOCALAPPDATA": "AppData/Local"}.get(key, key)
        folder.mkdir(parents=True, mode=0o700)
        env[key] = str(folder)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        env[name] = env[name.lower()] = "http://127.0.0.1:9"
    env["NO_PROXY"] = env["no_proxy"] = "localhost,127.0.0.1"
    return env


@contextmanager
def sandbox():
    # On Windows mkdtemp can retry PermissionError up to TMP_MAX times on an
    # inaccessible temp drive. Fail closed on the requested root instead.
    configured = next((os.environ[k] for k in ("TMPDIR", "TEMP", "TMP") if os.environ.get(k)), None)
    parent = Path(configured or tempfile.gettempdir())
    if not parent.is_absolute() or str(parent).startswith(("\\\\", "//")):
        raise Failure("unsafe-state")
    root = parent.resolve(strict=True) / ("apcheck-host-" + secrets.token_hex(12))
    root.mkdir(mode=0o700)
    try:
        yield root
    finally:
        # Windows can keep a directory handle open briefly after the final child exits.
        deadline = time.monotonic() + 8
        while True:
            try:
                shutil.rmtree(root)
                break
            except FileNotFoundError:
                if not root.exists():
                    break
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise Failure("cleanup-failed") from None
            time.sleep(0.15)


def _windows_job(proc):
    """Bind the waiting worker before sending the request. Close kills its descendants."""
    if sys.platform != "win32":
        raise Failure("unsafe-state")
    import ctypes as c
    from ctypes import wintypes as w

    class Limits(c.Structure):
        _fields_ = [
            ("process_time", c.c_longlong),
            ("job_time", c.c_longlong),
            ("flags", w.DWORD),
            ("min_ws", c.c_size_t),
            ("max_ws", c.c_size_t),
            ("active", w.DWORD),
            ("affinity", c.c_size_t),
            ("priority", w.DWORD),
            ("scheduling", w.DWORD),
        ]

    class Extended(c.Structure):
        _fields_ = [("basic", Limits), ("io", c.c_ulonglong * 6), ("memory", c.c_size_t * 4)]

    kernel = c.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateJobObjectW
    create.argtypes = [w.LPVOID, w.LPCWSTR]
    create.restype = w.HANDLE
    assign = kernel.AssignProcessToJobObject
    assign.argtypes = [w.HANDLE, w.HANDLE]
    configure = kernel.SetInformationJobObject
    configure.argtypes = [w.HANDLE, c.c_int, w.LPVOID, w.DWORD]
    close = kernel.CloseHandle
    close.argtypes = [w.HANDLE]
    job = create(None, None)
    if not job:
        raise Failure("unsafe-state")
    info = Extended()
    info.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not configure(job, 9, c.byref(info), c.sizeof(info)) or not assign(job, int(proc._handle)):
        close(job)
        raise Failure("unsafe-state")

    def release():
        if not close(job):
            raise Failure("cleanup-failed")

    return release


@contextmanager
def owned_worker(cmd: list[str], cwd: Path, env: dict[str, str], output):
    """The worker waits on stdin until this supervisor establishes ownership."""
    windows = os.name == "nt"
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdin=subprocess.PIPE,
        stdout=output,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        start_new_session=not windows,
    )
    release = None
    try:
        if windows:
            release = _windows_job(proc)
        yield proc
    finally:
        try:
            if release:
                release()
            elif sys.platform != "win32":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        finally:
            if proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                raise Failure("cleanup-failed") from None
            finally:
                if proc.stdin:
                    proc.stdin.close()
