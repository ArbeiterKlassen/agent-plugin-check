from __future__ import annotations

import hashlib
import json
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .archives import scan_package
from .electron import check_entry
from .maintenance import check_log
from .rules import BUDGETS, RuleSet
from .scheduler import check_tasks


@dataclass(frozen=True)
class Target:
    path: Path
    name: str = ""
    host: str = "local"
    external: bool = False
    expected: str = ""
    identity: str = ""


def manifest(path: Path) -> dict:
    if path.stat().st_size > 2_000_000:
        raise ValueError("manifest too large")
    obj = json.loads(path.read_text("utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError("expected object")
    return obj


def discover(codex=None, dsh=None, skills=()):
    """Cache directories are inventory, never evidence that a plugin is running."""
    targets = []
    if codex:
        c = Path(codex).expanduser()
        for p in sorted((c / "plugins/cache").glob("*/*/*")):
            if p.is_dir() and (p / ".codex-plugin/plugin.json").is_file():
                targets.append(
                    Target(
                        p,
                        p.relative_to(c / "plugins/cache").as_posix(),
                        "codex-cache",
                        not p.resolve().is_relative_to((c / "plugins/cache").resolve()),
                    )
                )
        if (c / "skills").is_dir():
            skills = [*skills, c / "skills"]
        if not targets and not (c / "skills").is_dir():
            raise ValueError("no Codex cache or skills found")
    if dsh:
        profile = Path(dsh).expanduser()
        package = manifest(profile / "package.json")
        bundles = package.get("dsh", {}).get("profile", {}).get("bundles", [])
        if not isinstance(bundles, list):
            raise ValueError("bad bundles")
        for dep in sorted(package.get("dependencies", {})):
            root = profile / "node_modules"
            path = root / dep
            if not path.is_relative_to(root) or ".." in path.parts or "\\" in dep or ":" in dep:
                raise ValueError("invalid dependency path")
            targets.append(
                Target(
                    path,
                    dep,
                    "dsh-bundle" if dep in bundles else "dsh-dependency",
                    not path.resolve().is_relative_to(root.resolve()),
                )
            )
    for top in skills:
        group = Path(top).expanduser().resolve().parent.name.lstrip(".") + "-skills"
        for path in sorted(Path(top).expanduser().iterdir()):
            if path.is_dir() and path.name not in (".git", "node_modules", "archive"):
                targets.append(
                    Target(
                        path,
                        path.name,
                        group,
                        not path.resolve().is_relative_to(Path(top).expanduser().resolve()),
                    )
                )
    return targets


def policy_file(path):
    if not path:
        return {}
    policy = tomllib.loads(Path(path).read_text("utf-8-sig"))
    if policy.keys() - {"ignore", "file_bytes", "max_files", *BUDGETS}:
        raise ValueError("unknown policy setting")
    for k in ("file_bytes", "max_files", *BUDGETS):
        if k in policy and (type(policy[k]) is not int or policy[k] < 1):
            raise ValueError("invalid budget")
    for i in policy.get("ignore", []):
        if (
            not isinstance(i, dict)
            or set(i) != {"rule", "target", "file", "reason"}
            or not all(isinstance(v, str) and v.strip() for v in i.values())
        ):
            raise ValueError("exceptions require rule, target, file and reason")
    return policy


def previous(path):
    if not path:
        return None
    d = json.loads(Path(path).read_text("utf-8-sig"))
    if d.get("schema") != 1 or not isinstance(d.get("findings"), list):
        raise ValueError("unsupported baseline")
    return d


def assess(
    targets,
    *,
    policy=None,
    baseline=None,
    gate="error",
    probes=(),
    fingerprint=False,
    compatibility=None,
    rules: RuleSet | None = None,
):
    """Scan explicit targets, compare against a prior report and evaluate the gate."""
    return _assess(
        targets,
        policy=policy,
        baseline=baseline,
        gate=gate,
        probes=probes,
        fingerprint=fingerprint,
        compatibility=compatibility,
        rules=rules,
    )


def _assess(
    targets,
    *,
    policy,
    baseline,
    gate,
    probes,
    planned=(),
    refusal=None,
    tasks=None,
    fingerprint=False,
    compatibility=None,
    rules: RuleSet | None = None,
):
    if gate not in ("error", "review", "new"):
        raise ValueError("unknown gate")
    if gate == "new" and baseline is None:
        raise ValueError("new requires a baseline")
    if rules is not None and not isinstance(rules, RuleSet):
        raise ValueError("rules must be a RuleSet")
    if baseline and "custom_rules" in baseline:
        old = baseline["custom_rules"]
        if not isinstance(old, dict) or old.get("schema") != 1 or not isinstance(old.get("rules"), list):
            raise ValueError("invalid custom rule baseline")
        known = {r.id for r in rules.rules} if rules else set()
        if any(not isinstance(row, dict) or row.get("id") not in known for row in old["rules"]):
            raise ValueError("baseline rules missing: supply the original pack or start a fresh baseline")
    policy = policy or {}
    prior = {r["id"]: r for r in (baseline or {}).get("findings", []) if not r.get("ignored")}
    results: list[dict[str, Any]] = []
    inventory = []
    skills: dict[tuple[str, str], list] = {}
    names = set()
    used: Counter[str] = Counter()

    def add(target, rule, severity, file, line, msg, anchor=""):
        key = json.dumps([target, rule, file, anchor], ensure_ascii=False)
        used[key] += 1
        fid = hashlib.sha256((key + str(used[key])).encode()).hexdigest()[:20]
        ignore = (
            next(
                (
                    x["reason"]
                    for x in policy.get("ignore", [])
                    if (x["rule"], x["target"], x["file"]) == (rule, target, file)
                ),
                None,
            )
            if severity == "review"
            else None
        )
        results.append(
            dict(
                id=fid,
                rule=rule,
                target=target,
                file=file,
                line=line,
                severity=severity,
                message=msg,
                ignored=ignore,
                delta=("existing" if fid in prior else "new") if baseline is not None else "current",
            )
        )

    if tasks is not None:
        group = "scheduler/dsh"
        names.add(group)
        task_inventory = check_tasks(tasks, lambda *args: add(group, *args))
        task_inventory.pop("skills")
        inventory.append(dict(name=group, host="scheduler", **task_inventory))

    scanned = False
    for target in targets:
        name = target.host + "/" + (target.name or target.path.resolve().name)
        if name in names:
            raise ValueError("duplicate target " + name)
        names.add(name)

        def report(*args, _name=name):
            add(_name, *args)

        if target.external:
            report("SCOPE.LINK", "review", "", 1, "外部链接未自动跟随。需要时显式传入该目录。")
            inv: dict = dict(files=0, skipped=1, bytes=0, signals={}, skills=[], version="")
        elif target.host == "electron":
            inv = check_entry(target.path, report, target.expected, target.identity)
            if refusal:
                report("UPDATE." + refusal[0], "error", "", 1, refusal[1])
        elif target.host == "update-log":
            inv = check_log(target.path, report)
        else:
            scanned = True
            inv = scan_package(
                target.path,
                policy,
                report,
                rules=rules,
                fingerprint=fingerprint
                or (compatibility is not None and not target.host.endswith("-skills")),
            )
        for tag, h, file in inv.pop("skills"):
            skills.setdefault((target.host, tag), []).append((name, h, file))
        inventory.append(dict(name=name, host=target.host, **inv))
    if rules and not scanned:
        raise ValueError("custom rules require plugin or skill targets")
    for (host, tag), matches in skills.items():
        if len({x[1] for x in matches}) > 1 and host != "codex-cache":
            for name, _, file in matches:
                add(
                    name,
                    "SKILL.DRIFT",
                    "review",
                    file,
                    1,
                    "同一范围有多份同名技能且内容不同，请核对加载顺序。",
                    tag,
                )
    probes = list(probes)
    for probe in probes:
        name = "probe/" + probe["name"]
        if name in names:
            raise ValueError("duplicate probe")
        names.add(name)
        if not probe["passed"]:
            add(name, "RUN.FAIL", "error", "", 1, probe["reason"])
    if not names and not planned:
        raise ValueError("no targets or probes")
    if baseline:
        oldnames = {x["name"] for x in baseline["inventory"]} | {
            "probe/" + x["name"] for x in baseline["probes"]
        }
        for missing in sorted(oldnames - names - {"probe/" + p for p in planned}):
            add(missing, "SCOPE.MISSING", "error", "", 1, "基线中的检查对象未参与本次验收。")
    matrix = compatibility.matrix(inventory, add) if compatibility is not None else []
    for f in results:
        f["blocks"] = not f["ignored"] and (
            gate == "review"
            or (
                f["severity"] == "error"
                and (
                    gate != "new"
                    or f["delta"] == "new"
                    or f["rule"].startswith(("RUN.", "SCOPE.", "UPDATE.", "HOST."))
                )
            )
        )
    status = "fail" if any(r["blocks"] for r in results) else "pass"
    gone = sorted(set(prior) - {r["id"] for r in results})
    return dict(
        schema=1,
        **({"custom_rules": rules.describe()} if rules else {}),
        gate=gate,
        status=status,
        inventory=inventory,
        compatibility=matrix,
        findings=results,
        probes=probes,
        absent=gone,
        summary=dict(
            targets=len(inventory),
            files=sum(t["files"] for t in inventory),
            errors=sum(r["severity"] == "error" for r in results),
            reviews=sum(r["severity"] == "review" and not r["ignored"] for r in results),
            blockers=sum(r["blocks"] for r in results),
            ignored=sum(bool(r["ignored"]) for r in results),
        ),
    )
