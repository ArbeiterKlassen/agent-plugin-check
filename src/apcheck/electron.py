"""Read the installed entry point without loading JavaScript or extracting archives."""

from __future__ import annotations

import json
import re
import struct
from pathlib import Path
from typing import BinaryIO

MAX_MANIFEST = 2_000_000
MAX_HEADER = 32 * 1024 * 1024


def _parts(main: str) -> list[str]:
    parts = [p for p in main.replace("\\", "/").split("/") if p != "."]
    if not parts or any(not p or p == ".." or ":" in p or "\0" in p for p in parts):
        raise ValueError("unsafe entry")
    return parts


def _regular(root: Path, parts: list[str], limit: int | None = None) -> Path:
    item = root.joinpath(*parts)
    if not item.resolve().is_relative_to(root) or not item.is_file():
        raise ValueError("missing or external file")
    size = item.stat().st_size
    if size <= 0 or (limit is not None and size > limit):
        raise ValueError("bad file length")
    return item


def _manifest(raw: bytes) -> tuple[str, str, list[str]]:
    obj = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError("bad manifest")
    name, version, main = obj.get("name"), obj.get("version"), obj.get("main", "index.js")
    if not all(isinstance(s, str) and s.strip() and len(s) <= 512 for s in (name, version, main)):
        raise ValueError("bad metadata")
    return str(name), str(version), _parts(main)


def _header(stream: BinaryIO) -> tuple[dict, int]:
    # Electron ASAR uses two Pickles. The second contains a length-prefixed JSON string.
    prefix, size, payload, length = struct.unpack("<4I", stream.read(16))
    if prefix != 4 or size > MAX_HEADER or payload + 4 != size or size != 8 + ((length + 3) & ~3):
        raise ValueError("bad ASAR prefix")
    header = json.loads(stream.read(length).decode("utf8"))
    if not isinstance(header, dict):
        raise ValueError("bad ASAR header")
    return header, size + 8


def _member(root, header, base, total, parts, limit=None):
    node = header
    for part in parts:
        node = node["files"][part]
    size = node["size"]
    if type(size) is not int or size < 1 or (limit and size > limit) or "link" in node:
        raise ValueError("bad ASAR member")
    if node.get("unpacked") is True:
        path = _regular(root, ["app.asar.unpacked", *parts], limit)
        if path.stat().st_size != size:
            raise ValueError("missing unpacked data")
        return path.read_bytes() if limit else None
    if not re.fullmatch(r"[0-9]{1,20}", node["offset"]):
        raise ValueError("bad ASAR offset")
    start = base + int(node["offset"])
    if start + size > total:
        raise ValueError("truncated ASAR")
    return (start, size) if limit else None


def inspect_entry(root: Path) -> tuple[str, str, str]:
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("expected resources directory")
    if (root / "app.asar").exists():
        path = _regular(root, ["app.asar"])
        total = path.stat().st_size
        with path.open("rb") as stream:
            header, base = _header(stream)
            ref = _member(root, header, base, total, ["package.json"], MAX_MANIFEST)
            if isinstance(ref, bytes):
                raw = ref
            else:
                stream.seek(ref[0])
                raw = stream.read(ref[1])
            name, version, main = _manifest(raw)
            _member(root, header, base, total, main)
        return name, version, "app.asar"
    app = root / "app"
    if app.resolve() != app:
        raise ValueError("linked app")
    name, version, main = _manifest(_regular(app, ["package.json"], MAX_MANIFEST).read_bytes())
    _regular(app, main)
    return name, version, "app"


def check_entry(path, report, expected="", identity=""):
    signals: dict[str, int] = {}
    name, version = "", ""
    try:
        name, version, kind = inspect_entry(path)
        signals[kind] = 1
        if identity and name != identity:
            report("UPDATE.IDENTITY", "error", "", 1, "维护后应用名称改变。请核对安装目标。")
        if expected and version != expected:
            report("UPDATE.VERSION", "error", "", 1, "应用版本与预期不一致。请核对安装产物。")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, struct.error):
        report(
            "UPDATE.ENTRY",
            "error",
            "",
            1,
            "无法核验 app.asar 或 app 的清单和主入口。停止启动，核对备份后恢复。",
        )
    return dict(
        files=2 if signals else 0,
        bytes=0,
        skipped=0,
        signals=signals,
        skills=[],
        version=version,
        application=name,
    )
