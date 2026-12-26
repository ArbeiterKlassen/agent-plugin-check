"""Portable declarative rules. Only explicitly named local TOML inputs are read."""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
import stat
import tomllib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Format limits bound parsing even before a policy is applied to target files.
MAX_SOURCES = 32
MAX_DIRECTORY_ENTRIES = 128
MAX_SOURCE_BYTES = 64 * 1024
MAX_RULES = 128
SCOPES = ("python", "javascript", "skill", "manifest")
BUDGETS = {"rule_work_bytes": 128 * 1024**2, "rule_findings": 500}


def _text(value: object, limit: int) -> bool:
    return (
        isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and bool(value.strip())
    )


@dataclass(frozen=True, slots=True)
class Rule:
    """Check each matching file individually. No regex, executable code or file access."""

    id: str
    scope: str
    severity: str
    message: str
    check: str
    value: str | int
    under: str = ""
    digest: str = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not re.fullmatch(r"LOCAL\.[A-Z][A-Z0-9_]{0,47}", self.id):
            raise ValueError("use a LOCAL.NAME rule ID")
        if self.scope not in SCOPES or self.severity not in ("review", "error"):
            raise ValueError("invalid scope or severity")
        if not _text(self.message, 320):
            raise ValueError("expected a short printable message")
        if not isinstance(self.under, str) or (
            self.under
            and (
                not _text(self.under, 160)
                or not self.under.endswith("/")
                or any(c in self.under for c in r"\:*?[]")
                or any(part in ("", ".", "..") for part in self.under[:-1].split("/"))
            )
        ):
            raise ValueError("under must be a relative directory ending in /")
        if self.check == "max_bytes":
            if type(self.value) is not int or self.value < 1:
                raise ValueError("max_bytes requires a positive integer")
        elif self.check not in ("forbid", "require") or not _text(self.value, 256):
            raise ValueError("use forbid or require with a short printable literal")
        # A wording-only edit should not cause a new baseline finding.
        fields = [1, self.id, self.scope, self.severity, self.under, self.check, self.value]
        raw = json.dumps(fields, separators=(",", ":")).encode()
        object.__setattr__(self, "digest", hashlib.sha256(raw).hexdigest())

    def finding_line(self, body: str, size: int) -> int | None:
        if self.check == "max_bytes":
            return 1 if size > int(self.value) else None
        index = body.find(str(self.value))
        if self.check == "require":
            return 1 if index < 0 else None
        return body.count("\n", 0, index) + 1 if index >= 0 else None


def _mode(path: Path) -> int:
    info = path.lstat()
    if (
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("links are not allowed in rule packs")
    return info.st_mode


def _sources(paths: Iterable[str | Path]) -> Iterator[Path]:
    for number, name in enumerate(paths, 1):
        if number > MAX_SOURCES:
            raise ValueError("too many rule inputs")
        path = Path(name).expanduser()
        if path.drive.startswith("\\\\"):
            raise ValueError("use local rule packs")
        if not stat.S_ISDIR(_mode(path)):
            yield path
            continue
        with os.scandir(path) as entries:
            children = list(itertools.islice(entries, MAX_DIRECTORY_ENTRIES + 1))
        if len(children) > MAX_DIRECTORY_ENTRIES:
            raise ValueError("rule directory has too many entries")
        files = sorted(Path(entry.path) for entry in children if entry.name.endswith(".toml"))
        if not files:
            raise ValueError("no .toml rules in directory")
        yield from files


def _parse(path: Path) -> list[Rule]:
    if path.suffix != ".toml" or not stat.S_ISREG(_mode(path)):
        raise ValueError("expected a regular .toml rule file")
    with path.open("rb") as stream:
        raw = stream.read(MAX_SOURCE_BYTES + 1)
    if len(raw) > MAX_SOURCE_BYTES:
        raise ValueError("rule file too large")
    try:
        data = tomllib.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError, OverflowError) as exc:
        raise ValueError("invalid UTF-8 TOML") from exc
    if set(data) != {"schema", "rules"} or type(data["schema"]) is not int or data["schema"] != 1:
        raise ValueError("expected schema = 1 and [[rules]]")
    rows = data["rules"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_RULES:
        raise ValueError("expected a nonempty bounded rule list")
    rules = []
    for index, row in enumerate(rows, 1):
        try:
            rules.append(Rule(**row))
        except TypeError as exc:
            raise ValueError(f"rule {index}: missing or unknown fields") from exc
        except ValueError as exc:
            raise ValueError(f"rule {index}: {exc}") from exc
    return rules


@dataclass(frozen=True, slots=True)
class RuleSet:
    """Immutable snapshot, reusable across packages and pre/post maintenance scans."""

    rules: tuple[Rule, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.rules, tuple) or not 1 <= len(self.rules) <= MAX_RULES:
            raise ValueError(f"provide a tuple of 1 to {MAX_RULES} rules")
        if not all(isinstance(rule, Rule) for rule in self.rules):
            raise ValueError("expected Rule objects")
        if len({r.id for r in self.rules}) != len(self.rules):
            raise ValueError("duplicate custom rule ID")
        object.__setattr__(self, "rules", tuple(sorted(self.rules, key=lambda rule: rule.id)))

    @classmethod
    def load(cls, paths: Iterable[str | Path] | str | Path) -> RuleSet:
        sources = [paths] if isinstance(paths, (str, Path)) else paths
        rules: list[Rule] = []
        for number, path in enumerate(_sources(sources), 1):
            if number > MAX_SOURCES:
                raise ValueError("too many rule files")
            try:
                rules.extend(_parse(path))
            except ValueError as exc:
                raise ValueError(f"rule file {number}: {exc}") from exc
            if len(rules) > MAX_RULES:
                raise ValueError("too many custom rules")
        return cls(tuple(rules))

    def describe(self) -> dict[str, Any]:
        return {
            "schema": 1,
            "rules": [
                dict(id=r.id, scope=r.scope, severity=r.severity, check=r.check, sha256=r.digest)
                for r in self.rules
            ],
        }


class RuleScanner:
    """Per-target counters. Resource exhaustion never stops the built-in checks."""

    def __init__(self, rules: RuleSet, policy: dict, report: Callable[..., None]) -> None:
        self.groups = {scope: [r for r in rules.rules if r.scope == scope] for scope in SCOPES}
        self.report = report
        self.limits = {k: policy.get(k, v) for k, v in BUDGETS.items()}
        if any(type(n) is not int or n < 1 for n in self.limits.values()):
            raise ValueError("invalid custom rule budget")
        self.stats = dict(checks=0, work_bytes=0, findings=0, exhausted=False)

    def selected(self, scope: str, file: str) -> bool:
        return any(file.startswith(r.under) for r in self.groups[scope])

    def inspect(self, scope: str, file: str, body: str, size: int) -> None:
        if self.stats["exhausted"]:
            return
        for rule in self.groups[scope]:
            if not file.startswith(rule.under):
                continue
            if self.stats["work_bytes"] + size > self.limits["rule_work_bytes"]:
                self._stop(file)
                return
            self.stats["work_bytes"] += size
            self.stats["checks"] += 1
            line = rule.finding_line(body, size)
            if line is None:
                continue
            if self.stats["findings"] >= self.limits["rule_findings"]:
                self._stop(file)
                return
            self.stats["findings"] += 1
            self.report(rule.id, rule.severity, file, line, rule.message, rule.digest)

    def _stop(self, file: str) -> None:
        self.stats["exhausted"] = True
        self.report("SCOPE.RULE_LIMIT", "error", file, 1, "自定义规则超过目标预算，检查未完成。")
