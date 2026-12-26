"""Static rules. Never import or execute a target, its build scripts or configuration."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import stat
from collections import Counter
from pathlib import Path

import tree_sitter_javascript as js
import yaml
from tree_sitter import Language, Parser, Query, QueryCursor

from .rules import RuleScanner, RuleSet

LANG = Language(js.language())
QUERY = Query(
    LANG,
    """
(import_statement source: (string) @import)
(export_statement source: (string) @import)
(call_expression function: [(identifier) @call (member_expression property: (property_identifier) @call)])
(catch_clause body: (statement_block) @catch)
""",
)
SKIP = {
    "node_modules",
    ".git",
    "archive",
    "__pycache__",
    ".venv",
    "venv",
    ".tox",
    ".cache",
    "coverage",
    "third_party",
    "vendor",
    "site-packages",
    ".mypy_cache",
    ".ruff_cache",
    "tests",
    "__tests__",
    "fixtures",
    "examples",
}
JS = {".js", ".mjs", ".cjs", ".jsx"}
MANIFESTS = {"package.json", "dsh-plugin.json", ".codex-plugin/plugin.json", ".mcp.json"}


def _scope(file: str, path: Path) -> str | None:
    if file in MANIFESTS:
        return "manifest"
    if path.name == "SKILL.md":
        return "skill"
    if path.suffix == ".py":
        return "python"
    if path.suffix in JS:
        return "javascript"
    return None


def linked(p):
    return p.is_symlink() or bool(
        getattr(p.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def check_skill(body, file, report, info):
    match = re.match(r"^---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", body, re.DOTALL)
    if not match:
        report("SKILL.HEADER", "error", file, 1, "缺少 YAML 头部和结束分隔符。")
        return
    try:
        front = yaml.load(match[1], Loader=yaml.BaseLoader)
    except (yaml.YAMLError, RecursionError) as e:
        at = getattr(e, "problem_mark", None)
        report(
            "SKILL.YAML",
            "error",
            file,
            at.line + 2 if at else 1,
            "YAML 无法解析。含冒号的描述可使用折叠块。",
        )
        return
    if not isinstance(front, dict) or not all(
        isinstance(front.get(k), str) and front[k].strip() for k in ("name", "description")
    ):
        report("SKILL.META", "error", file, 1, "需要非空的 name 和 description。")
        return
    info["skills"].append((front["name"], hashlib.sha256(body.encode()).hexdigest(), file))


def scan_target(path, policy, report, *, rules: RuleSet | None = None):
    root = Path(path).expanduser().resolve()
    signals: Counter[str] = Counter()
    info: dict = {"files": 0, "skipped": 0, "bytes": 0, "signals": signals, "skills": [], "version": ""}
    custom = RuleScanner(rules, policy, report) if rules else None
    if custom:
        info["rule_stats"] = custom.stats
    if not root.is_dir():
        report("SCOPE.ROOT", "error", "", 1, "检查目录不存在。")
        return info
    max_bytes = policy.get("file_bytes", 2_000_000)
    max_files = policy.get("max_files", 8000)
    parser = Parser(LANG)

    # Never trust a target-supplied path outside the selected package.
    def local(p):
        return p.resolve().is_relative_to(root) and p.exists()

    def entry(item, base, file, kind):
        if not isinstance(item, str) or not item or "*" in item:
            return
        p = base / item
        exists = local(p)
        if not exists and not p.suffix:
            exists = any(local(Path(str(p) + ext)) for ext in (".js", ".cjs", ".json"))
        if not exists:
            report(kind, "error", file, 1, "清单引用的本地入口缺失或位于检查范围之外。", item)

    version_priority = 0

    def package(body, file):
        nonlocal version_priority
        try:
            d = json.loads(body)
            if not isinstance(d, dict):
                raise ValueError()
        except (ValueError, RecursionError) as exc:
            report("PKG.JSON", "error", file, getattr(exc, "lineno", 1), "清单必须是有效的 JSON 对象。")
            return
        # A Node wrapper or MCP settings file must not override a plugin's own version.
        rank = {"package.json": 1, "dsh-plugin.json": 2, ".codex-plugin/plugin.json": 3}.get(file, 0)
        value = d.get("version")
        if rank > version_priority and isinstance(value, str):
            info["version"] = value if len(value) <= 60 else ""
            version_priority = rank
        if file == "package.json":
            entry(d.get("main"), root, file, "PKG.ENTRY")
            bins = d.get("bin")
            for b in bins.values() if isinstance(bins, dict) else [bins]:
                entry(b, root, file, "PKG.BIN")
        elif file == ".codex-plugin/plugin.json":
            for k in ("skills", "mcpServers"):
                val = d.get(k)
                for v in val if isinstance(val, list) else [val]:
                    if isinstance(v, str) and v.startswith("./"):
                        entry(v, root, file, "PKG.ASSET")
        elif file == ".mcp.json":
            if not isinstance(d.get("mcpServers"), dict):
                report("PKG.MCP", "review", file, 1, "未找到 mcpServers 对象，请确认宿主使用的清单格式。")

    def javascript(data, file, p):
        tree = parser.parse(data)
        captures = QueryCursor(QUERY).captures(tree.root_node)
        if tree.root_node.has_error:
            report("JS.PARSE", "review", file, 1, "JS 语法树不完整，请用实际构建器确认。")
        for node in sorted(captures.get("import", []), key=lambda n: n.start_byte):
            target = data[node.start_byte + 1 : node.end_byte - 1].decode()
            if not target.startswith(("./", "../")) or not target.endswith((".mjs", ".js", ".cjs")):
                continue
            dest = p.parent / target
            if local(dest):
                continue
            server = (
                p.suffix in (".mjs", ".cjs")
                or file.startswith(("lib/", "dist/", "server/", "src/"))
                or file == "index.js"
            )
            inside = dest.resolve().is_relative_to(root)
            built = file.startswith("src/") and any(local(dest.with_suffix(ext)) for ext in (".ts", ".tsx"))
            level = "error" if server and inside and not built else "review"
            report(
                "JS.IMPORT",
                level,
                file,
                node.start_point[0] + 1,
                "相对导入未在包内解析。检查打包清单、构建输出或虚拟路由。",
                target,
            )
        points: dict[str, int] = {}
        for node in captures.get("call", []):
            name = data[node.start_byte : node.end_byte].decode()
            if name in ("spawn", "execFile", "spawnSync", "execFileSync", "execSync"):
                signals["spawn"] += 1
            if name in (
                "readFileSync",
                "writeFileSync",
                "appendFileSync",
                "readdirSync",
                "execSync",
                "spawnSync",
                "execFileSync",
            ):
                signals["sync"] += 1
            if name in (
                "setInterval",
                "clearInterval",
                "readFileSync",
                "arrayBuffer",
                "gzipSync",
                "fetch",
                "AbortController",
            ):
                points[name] = min(node.start_point[0] + 1, points.get(name, 10**9))
            if name == "setInterval":
                signals["timer"] += 1
        signals["empty_catch"] += sum(n.named_child_count == 0 for n in captures.get("catch", []))
        if "setInterval" in points:
            if "clearInterval" not in points:
                report(
                    "JS.TIMER",
                    "review",
                    file,
                    points["setInterval"],
                    "定时器没有同文件清理点，请验证卸载和重载。",
                )
            if "fetch" in points:
                report(
                    "JS.POLL",
                    "review",
                    file,
                    points["setInterval"],
                    "定时器与网络请求共存，请注入慢响应验证重叠和取消。",
                )
            if "readFileSync" in points:
                report(
                    "JS.IO",
                    "review",
                    file,
                    points["readFileSync"],
                    "同步全读与定时器共存。检查未变化文件的重复读取。",
                )
        if "arrayBuffer" in points and "gzipSync" in points:
            report(
                "JS.BUFFER",
                "review",
                file,
                points["arrayBuffer"],
                "完整响应缓冲与同步压缩共存。验证读入前和读入过程的大小预算。",
            )

    def unreadable(err):
        report("SCOPE.READ", "error", "", 1, "部分目录无法读取。")

    for cur, ds, fs in os.walk(root, onerror=unreadable):
        base = Path(cur)
        ds[:] = [d for d in sorted(ds) if d not in SKIP and not linked(base / d)]
        for f in sorted(fs):
            p = base / f
            file = p.relative_to(root).as_posix()
            scope = _scope(file, p)
            if scope is None:
                continue
            if info["files"] + info["skipped"] >= max_files:
                report("SCOPE.LIMIT", "error", "", 1, "超出文件数预算，扫描未完成。")
                return info
            try:
                if linked(p) or not p.is_file() or p.stat().st_size > max_bytes:
                    info["skipped"] += 1
                    required = scope in ("manifest", "skill") or (custom and custom.selected(scope, file))
                    report(
                        "SCOPE.SKIP",
                        "error" if required else "review",
                        file,
                        1,
                        "文件超限、链接或特殊文件，未扫描。",
                    )
                    continue
                with p.open("rb") as fd:
                    data = fd.read(max_bytes + 1)
                if len(data) > max_bytes:
                    raise ValueError()
                body = data.decode("utf-8-sig")
                info["files"] += 1
                info["bytes"] += len(data)
                if custom:
                    custom.inspect(scope, file, body, len(data))
                if scope == "manifest":
                    package(body, file)
                elif scope == "skill":
                    check_skill(body, file, report, info)
                elif scope == "python":
                    try:
                        ast.parse(body)
                    except SyntaxError as exc:
                        report("PY.SYNTAX", "error", file, exc.lineno or 1, "当前 Python 无法解析此文件。")
                else:
                    javascript(data, file, p)
            except (OSError, ValueError, RecursionError, RuntimeError):
                report("SCOPE.READ", "error", file, 1, "文件读取或解析未完成。")
    if not info["files"]:
        report("SCOPE.EMPTY", "error", "", 1, "没有可检查的清单、技能或源文件。")
    return info
