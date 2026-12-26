"""Fingerprint an explicit release tree, including assets the static rules do not parse."""

import hashlib
import os
import stat
from pathlib import Path

from .checks import linked

MAX_BYTES = 128 * 1024**2


def _stamp(st: os.stat_result) -> tuple[int, ...]:
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _tree(root: Path, limit: int) -> dict[str, tuple[int, ...]]:
    files: dict[str, tuple[int, ...]] = {}
    pending = [root]
    total = entries = 0
    while pending:
        with os.scandir(pending.pop()) as directory:
            for entry in directory:
                entries += 1
                path = Path(entry.path)
                rel = path.relative_to(root)
                if entries > 2 * limit or len(rel.parts) > 48 or linked(path):
                    raise ValueError()
                st = path.lstat()
                if stat.S_ISDIR(st.st_mode):
                    pending.append(path)
                    continue
                total += st.st_size
                if not stat.S_ISREG(st.st_mode) or total > MAX_BYTES or len(files) >= limit:
                    raise ValueError()
                files[rel.as_posix()] = _stamp(st)
    if not files:
        raise ValueError()
    return files


def _digest(root: Path, files: dict[str, tuple[int, ...]]) -> str:
    tree = hashlib.sha256(b"apcheck-tree-v1\0")
    for name in sorted(files):
        path = root / name
        if linked(path) or not path.resolve(strict=True).is_relative_to(root):
            raise ValueError()
        token = name.encode("utf-8")
        tree.update(len(token).to_bytes(4, "big"))
        tree.update(token)
        digest = hashlib.sha256()
        with path.open("rb") as source:
            stamp = files[name]
            # Windows fstat and lstat can report different ctimes on the same handle.
            # Compare device, inode, size and mtime here, and all fields on both lstat walks.
            if _stamp(os.fstat(source.fileno()))[:4] != stamp[:4]:
                raise ValueError()
            remaining = stamp[2]
            while remaining:
                buf = source.read(min(65536, remaining))
                if not buf:
                    raise ValueError()
                remaining -= len(buf)
                digest.update(buf)
            if source.read(1) or _stamp(os.fstat(source.fileno()))[:4] != stamp[:4]:
                raise ValueError()
        tree.update(digest.digest())
    return tree.hexdigest()


def inspect_tree(path, policy, report, scan, fingerprint):
    if not fingerprint:
        return scan(path, policy, report)
    root = Path(path).expanduser().resolve()
    limit = min(8000, policy.get("max_files", 8000))
    try:
        files = _tree(root, limit)
    except (OSError, ValueError, RuntimeError):
        files = {}
    inv = scan(path, policy, report)
    try:
        if not files:
            raise ValueError()
        digest = _digest(root, files)
        if _tree(root, limit) != files:
            raise ValueError()
        inv["artifact_sha256"] = digest
    except (OSError, ValueError, RuntimeError):
        inv["artifact_sha256"] = ""
        report(
            "HOST.ARTIFACT",
            "error",
            "",
            1,
            "产物无法完整绑定。检查链接、预算、读取权限和扫描期间的文件变化。",
        )
    return inv
