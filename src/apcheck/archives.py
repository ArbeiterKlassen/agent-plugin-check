"""Inspect distribution files using a bounded, disposable staging directory."""

import re
import shutil
import stat
import tarfile
import tempfile
import zipfile
from functools import partial
from pathlib import Path

from .artifact import inspect_tree
from .checks import scan_target


def scan_package(path, policy, report, *, fingerprint=False, rules=None):
    scan = partial(scan_target, rules=rules) if rules else scan_target
    if not path.is_file() or not path.name.lower().endswith((".tgz", ".tar.gz", ".zip")):
        return inspect_tree(path, policy, report, scan, fingerprint)
    seen: set[str] = set()
    total = 0
    with tempfile.TemporaryDirectory(prefix="apcheck-") as work:
        root = Path(work)

        def stage(name, size, src):
            nonlocal total
            parts = name.split("/")
            if (
                not name
                or len(parts) > 48
                or any(
                    not s
                    or s in (".", "..")
                    or s.endswith((".", " "))
                    or re.search(r"[\\:\x00-\x1f]", s)
                    or re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", s)
                    for s in parts
                )
            ):
                raise ValueError("invalid package member")
            total += size
            if (
                size < 0
                or total > 128 * 1024**2
                or name.casefold() in seen
                or len(seen) >= policy.get("max_files", 8000)
            ):
                raise ValueError("package limit or duplicate member")
            seen.add(name.casefold())
            file = root.joinpath(*parts)
            file.parent.mkdir(parents=True, exist_ok=True)
            with src, file.open("xb") as out:
                shutil.copyfileobj(src, out, length=65536)
                if out.tell() != size:
                    raise ValueError("short package member")

        if path.stat().st_size > 128 * 1024**2:
            raise ValueError("package exceeds 128 MiB")
        try:
            if path.name.lower().endswith(".zip"):
                with zipfile.ZipFile(path) as z:
                    for part in z.infolist():
                        if part.is_dir():
                            continue
                        if stat.S_ISLNK(part.external_attr >> 16):
                            raise ValueError("unsupported package link")
                        stage(part.filename, part.file_size, z.open(part))
            else:
                with tarfile.open(path, "r|gz") as tar:
                    for member in tar:
                        if member.isdir():
                            continue
                        if not member.isfile():
                            raise ValueError("unsupported package member type")
                        stage(member.name, member.size, tar.extractfile(member))
        except (tarfile.TarError, zipfile.BadZipFile, RuntimeError, EOFError) as e:
            raise ValueError("unreadable package") from e
        children = list(root.iterdir())
        if (
            len(children) == 1
            and children[0].is_dir()
            and children[0].name not in (".codex-plugin", "lib", "src", "dist", "skills")
        ):
            root = children[0]
        return inspect_tree(root, policy, report, scan, fingerprint)
