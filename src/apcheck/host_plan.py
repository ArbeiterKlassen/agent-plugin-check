"""Static, bounded discovery. No PATH search, subprocess, login, or plugin import."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import re
import stat
import sys
import tomllib
from dataclasses import asdict, dataclass
from itertools import islice
from pathlib import Path, PureWindowsPath

from .electron import inspect_entry
from .version import VERSION

DRIVERS = {"dsh": ("dsh-web", "web-ui"), "codex": ("codex-stdio", "app-server")}
VERSION_PATTERN = re.compile(r"[0-9][A-Za-z0-9._+-]{0,98}")
MODULES = Path("resources/app/dsh/node_modules/@deepseek-ai")
MAX_PROFILE = 64 * 1024
MAX_COMPONENT = 1024 * 1024 * 1024
PACKAGE = Path(__file__).parent.resolve()
DSH_ENTRIES = (
    "dsh-desktop-host/lib/cli.js",
    "dsh-desktop-host/lib/index.js",
    "dsh-session-format-catalog/lib/index.js",
    "dsh-session-store/lib/index.js",
    "dsh-session/lib/index.js",
    "dsh-web/lib/index.js",
    "dsh-host-webserver/lib/index.js",
    "dsh-web-frontend/dist/index.html",
)


@dataclass(frozen=True)
class Request:
    host: str
    executable: str = ""
    browser: str = ""
    version: str = ""
    cycles: int = 2
    turns: int = 128
    timeout_s: int = 240
    track: tuple[str, ...] = ()


@dataclass(frozen=True)
class Plan:
    request: Request
    path: str
    browser: str
    version: str
    reason: str
    fingerprint: str
    executable_sha256: str

    @property
    def ready(self):
        return self.reason == "ready"


def digest(value: object) -> str:
    raw = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _local(value: str) -> Path:
    if not isinstance(value, str) or not value or "\0" in value or value.startswith(("//", "\\\\")):
        raise ValueError("use absolute local paths")
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or (os.name == "nt" and ":" in value[2:]):
        raise ValueError("use absolute local paths")
    return path


def _check_file(path: Path, limit: int) -> os.stat_result:
    # Reject redirection even if it eventually resolves to another regular file.
    state = path.lstat()
    if (
        not stat.S_ISREG(state.st_mode)
        or not 0 < state.st_size <= limit
        or path.resolve(strict=True) != path
        or getattr(state, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("invalid input file")
    return state


def _file_sha(path: Path) -> str:
    before = _check_file(path, MAX_COMPONENT)
    with path.open("rb") as stream:
        result = hashlib.file_digest(stream, "sha256").hexdigest()
    after = _check_file(path, MAX_COMPONENT)
    if not os.path.samestat(before, after) or (before.st_mtime_ns, before.st_size) != (
        after.st_mtime_ns,
        after.st_size,
    ):
        raise ValueError("input changed")
    return result


def _tracking(values: object) -> tuple[str, ...]:
    if not isinstance(values, list) or len(values) > 32:
        raise ValueError("track expects up to 32 relative files")
    output = []
    for value in values:
        if (
            not isinstance(value, str)
            or not value
            or "\\" in value
            or ":" in value
            or "\0" in value
            or PureWindowsPath(value).anchor
            or any(p in {"", ".", ".."} for p in value.split("/"))
        ):
            raise ValueError("track paths must be relative to the installation")
        output.append(value)
    return tuple(sorted(set(output)))


def settings(
    path: Path | None, selected: list[str] | None = None, *, executable: str | None = None
) -> list[Request]:
    data = {}
    if executable is not None:
        if path is not None or not selected or len(selected) != 1:
            raise ValueError("use --executable with one --host and no config")
        data[selected[0]] = {"executable": executable}
    if path:
        absolute = _local(str(path.absolute()))
        _check_file(absolute, MAX_PROFILE)
        with absolute.open("rb") as f:
            raw = f.read(MAX_PROFILE + 1)
        if len(raw) > MAX_PROFILE:
            raise ValueError("profile too large")
        data = tomllib.loads(raw.decode("utf-8-sig"))
    limits = {"cycles": (1, 10), "turns": (32, 512), "timeout_s": (15, 3600)}
    if data.keys() - DRIVERS.keys() - limits.keys() - {"hosts"}:
        raise ValueError("unknown setting")
    hosts = data.get("hosts", list(DRIVERS))
    for names in (hosts, selected if selected is not None else hosts):
        if (
            not isinstance(names, list)
            or not names
            or any(not isinstance(n, str) or n not in DRIVERS for n in names)
            or len(names) != len(set(names))
        ):
            raise ValueError("select distinct supported hosts")
    if selected and not set(selected).issubset(hosts):
        raise ValueError("cannot add a host excluded by this profile")
    requests = []
    for host in DRIVERS:
        row = data.get(host, {})
        known = {"executable", "version", "track", *limits}
        if host == "dsh":
            known.add("browser")
        if not isinstance(row, dict) or row.keys() - known:
            raise ValueError("unknown host setting")
        for field in ("executable", "browser"):
            if field in row:
                _local(row[field])
        if "version" in row and (
            not isinstance(row["version"], str) or not VERSION_PATTERN.fullmatch(row["version"])
        ):
            raise ValueError("invalid pinned version")
        default = Request(host)
        opts = {}
        for field, (low, high) in limits.items():
            value = row.get(field, data.get(field, getattr(default, field)))
            if type(value) is not int or not low <= value <= high:
                raise ValueError("invalid budget")
            opts[field] = value
        if host in (selected or hosts):
            requests.append(
                Request(
                    host,
                    row.get("executable", ""),
                    row.get("browser", ""),
                    row.get("version", ""),
                    **opts,
                    track=_tracking(row.get("track", [])),
                )
            )
    return requests


class Unavailable(Exception):
    """A closed set of public reason codes. Never forward system error strings."""


def _known(folder: str, suffix: str) -> list[Path]:
    value = os.environ.get(folder)
    return [_local(value) / suffix] if value else []


def _choose(paths: list[Path], missing="not-found") -> Path:
    found = {p for p in paths if p.is_file()}
    if not found:
        raise Unavailable(missing)
    if len(found) != 1:
        raise Unavailable("multiple-installations")
    return found.pop()


def _installed(host: str) -> Path:
    if host == "dsh":
        return _choose(
            _known("LOCALAPPDATA", "Programs/DeepSeek Harness/DeepSeek Harness.exe")
            + _known("PROGRAMFILES", "DeepSeek Harness/DeepSeek Harness.exe")
        )
    if os.name != "nt":
        return _choose(
            [Path("/usr/local/bin/codex"), Path("/usr/bin/codex"), Path.home() / ".local/bin/codex"]
        )
    options: list[Path] = []
    for base in _known("LOCALAPPDATA", "OpenAI/Codex/bin"):
        if base.is_dir():
            with os.scandir(base) as it:
                for i, entry in enumerate(islice(it, 65)):
                    if i >= 64:
                        raise Unavailable("multiple-installations")
                    if re.fullmatch(r"[a-zA-Z0-9._-]{1,80}", entry.name) and entry.is_dir(
                        follow_symlinks=False
                    ):
                        options.append(base / entry.name / "codex.exe")
            options.append(base / "codex.exe")
    return _choose(options)


def _browser() -> Path:
    return _choose(
        [
            p
            for var in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")
            for p in _known(var, "Microsoft/Edge/Application/msedge.exe")
        ],
        "missing-dependency",
    )


def _runtime(host: str) -> dict[str, str]:
    files = ["host_plan.py", "host_worker.py", "hosts.py", "isolation.py", "version.py"]
    files += (
        ["dsh_web.py", "seed-dsh.mjs", "electron.py"] if host == "dsh" else ["codex_stdio.py", "fixture.py"]
    )
    return {
        **{name: _file_sha(PACKAGE / name) for name in files},
        "python": sys.version,
        "interpreter": _file_sha(Path(sys.executable).resolve(strict=True)),
        "runner": VERSION,
    }


def _web_assets(folder: Path) -> dict[str, str]:
    """Track the bounded top-level WebUI scripts and styles shipped beside index.html."""
    assets = {}
    with os.scandir(folder) as entries:
        for i, entry in enumerate(entries):
            if i >= 256:
                raise Unavailable("invalid-installation")
            if entry.name.endswith((".js", ".css", ".mjs")):
                assets["asset/" + entry.name] = _file_sha(folder / entry.name)
    if not any(k.endswith((".js", ".mjs")) for k in assets):
        raise Unavailable("invalid-installation")
    return assets


def discover(req: Request) -> Plan:
    """Bind the runner, host entry files and operator-selected extra files, not a whole OS."""
    path = browser = identity = ""
    version, reason = "unknown", "ready"
    parts: dict[str, str] = {}
    try:
        if req.host == "dsh" and os.name != "nt":
            raise Unavailable("unsupported-platform")
        exe = _choose([_local(req.executable)]) if req.executable else _installed(req.host)
        path = str(exe)
        if os.name == "nt" and exe.suffix.casefold() != ".exe":
            raise Unavailable("invalid-installation")
        if not os.access(exe, os.X_OK):
            raise Unavailable("invalid-installation")
        identity = parts["executable"] = _file_sha(exe)
        parts.update(_runtime(req.host))
        if req.host == "dsh":
            root = exe.parent
            name, detected, layout = inspect_entry(root / "resources")
            if (
                name != "@deepseek-ai/dsh-desktop"
                or layout != "app"
                or not VERSION_PATTERN.fullmatch(detected)
            ):
                raise Unavailable("invalid-installation")
            version = detected
            if req.version and req.version != version:
                raise Unavailable("unsupported-version")
            parts["package.json"] = _file_sha(root / "resources/app/package.json")
            for item in DSH_ENTRIES:
                parts[item] = _file_sha(root / MODULES / item)
            parts.update(_web_assets(root / MODULES / "dsh-web-frontend/dist/assets"))
            web = _choose([_local(req.browser)], "missing-dependency") if req.browser else _browser()
            if web.suffix.casefold() != ".exe":
                raise Unavailable("invalid-installation")
            browser = str(web)
            parts["browser"] = _file_sha(web)
            parts["playwright"] = importlib.metadata.version("playwright")
        for item in req.track:
            parts["extra/" + item] = _file_sha(exe.parent / item)
    except Unavailable as issue:
        reason = str(issue)
    except importlib.metadata.PackageNotFoundError:
        reason = "missing-dependency"
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        reason = "invalid-installation"
    fingerprint = digest([asdict(req), path, browser, version, reason, parts])
    return Plan(req, path, browser, version, reason, fingerprint, identity)
