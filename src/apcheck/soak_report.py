"""Compact local soak report. No external resources or scripts."""

from html import escape

CSS = """
:root{color-scheme:light dark;--bg:#f4f6fb;--fg:#1a293e;--muted:#52647e;
--line:#d3dbe7;--panel:#fff;--blue:#384fa7;--good:#006950;--bad:#b12936}
@media(prefers-color-scheme:dark){:root{--bg:#121722;--fg:#e4ebf7;--muted:#a9b5cf;
--line:#374158;--panel:#1b2232;--blue:#a4bbff;--good:#67dfac;--bad:#ffa49e}}
*{box-sizing:border-box}
body{margin:0 auto;padding:40px 5%;max-width:1180px;background:var(--bg);color:var(--fg);
font:15px/1.6 system-ui,sans-serif;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
header,section,summary{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
h1,h2,p{margin:0}h1{font-size:clamp(23px,4vw,36px)}h2{font-size:18px;margin-top:24px}
p,small,footer,dt{color:var(--muted)}
mark{display:block;color:var(--blue);font-size:12px;font-weight:650;letter-spacing:2px;background:none}
.yes{color:var(--good)}.no{color:var(--bad)}
dl{display:grid;grid-template-columns:repeat(4,1fr);margin:24px 0 16px;
padding:20px 0;border-block:1px solid var(--line);gap:10px}
dd{font-size:26px;margin:0;font-weight:650}summary{cursor:pointer;padding:15px 20px}
summary:before{content:'＋';color:var(--blue)}details[open] summary:before{content:'−'}
summary strong{flex:1;min-width:100px}details{background:var(--panel);border-bottom:1px solid var(--line)}
article{padding:0 20px 20px}svg{display:block;width:100%;height:64px;color:var(--blue)}
footer{margin-top:24px}code{font-size:13px}
@media(max-width:600px){dl{grid-template-columns:1fr 1fr}summary{padding:12px}
summary small{order:3;flex:0 0 100%}article{padding:0 12px 12px}body{padding-top:20px}}
"""


def delta(value):
    return "样本不足" if value is None else f"{value:+.2f}"


def chart(series):
    if len(series) < 2:
        return ""
    ys = [row[1] for row in series]
    scale = max(1, max(ys))
    points = " ".join(
        f"{(ms - series[0][0]) * 400 / (series[-1][0] - series[0][0]):.1f},{58 - rss * 55 / scale:.1f}"
        for ms, rss, _ in series
    )
    return (
        '<svg viewBox="0 0 400 62" preserveAspectRatio="none" role="img" aria-label="RSS 采样曲线">'
        f'<polyline points="{points}" vector-effect="non-scaling-stroke" fill="none" '
        'stroke="currentColor" stroke-width="2"/></svg>'
        f"<small>RSS 抽样 · 当前图纵轴 0 至 {scale:.2f} MiB，横轴为本次运行时间</small>"
    )


def detail(row):
    t, m = row["trend"], row["metrics"]
    return (
        "<article><section>"
        f"<span>有效采样 {t['usable']} / {t['samples']} · 跨度 {t['span_ms']} ms</span>"
        f"<span>RSS 变化 {delta(t['growth_mib'])} MiB · 句柄变化 {delta(t['growth_handles'])}</span>"
        f"</section><p>采样 RSS 峰值 {m.get('sampled_rss_mib', '—')} MiB · "
        f"子进程峰值 {m.get('sampled_children', '—')} · 输出 {m.get('output_bytes', '—')} B</p>"
        f'<code class="no">{escape(row["reason"])}</code>{chart(t["series_ms_mib_handles"])}</article>'
    )


def entry(row):
    state = '<b class="yes">通过</b>' if row["passed"] else '<b class="no">未通过</b>'
    extra = ""
    if "recovery" in row:
        outcome = "成功" if row["recovery"]["passed"] else "失败"
        extra = f"<article><b>独立进程重试{outcome}</b></article>" + detail(row["recovery"])
    return (
        f"<details><summary><strong>{escape(row['name'])}</strong>"
        f"<small>并发组 {row['worker']} · 第 {row['cycle']} 轮 · "
        f"{row['metrics'].get('duration_ms', '—')} ms</small>{state}</summary>"
        f"{detail(row)}{extra}</details>"
    )


def render(data):
    s, p = data["summary"], data["plan"]
    status = '<b class="yes">通过</b>' if data["status"] == "pass" else '<b class="no">未通过</b>'
    over = " · 已超时" if data["deadline_exceeded"] else ""
    if data["interrupted"]:
        over += " · 已中断"
    rows = "".join(entry(row) for row in sorted(data["runs"], key=lambda r: r["passed"]))
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>稳定性测试 · Agent Plugin Check</title><style>{CSS}</style></head><body>
<mark>AGENT PLUGIN CHECK / {escape(data["version"])}</mark>
<header><h1>稳定性测试</h1>{status}</header>
<p>{data["started_utc"]} · {p["jobs"]} 组并发 × {p["rounds"]} 轮 · 耗时 {data["elapsed_ms"] / 1000:.2f} s{over}</p>
<dl><div><dt>完成 / 计划</dt><dd>{s["completed"]} / {s["planned"]}</dd></div>
<div><dt>失败</dt><dd>{s["failed"]}</dd></div><div><dt>跳过</dt><dd>{s["skipped"]}</dd></div>
<div><dt>恢复 / 重试</dt><dd>{s["recovered"]} / {s["retries"]}</dd></div></dl>
<p>RSS 趋势可用 {s["rss_trends"]} 次，句柄或描述符趋势可用 {s["handle_trends"]} 次。
采样排除每个进程启动后的 {p["warmup_ms"]} ms。变化取末段与首段中位数之差，仅用于诊断。</p>
<p>RSS 增长限制 {p["max_growth_mib"] if p["max_growth_mib"] is not None else "未启用"} MiB ·
句柄增长限制 {p["max_growth_handles"] if p["max_growth_handles"] is not None else "未启用"}</p>
<h2>运行明细</h2><p>失败项优先显示，重试成功仍保留原始失败。</p><br>
{rows or "<p>未执行任何探针。</p>"}
<footer>本地重复测试不代表桌面宿主兼容性。<br>套件 SHA-256 <code>{escape(data["suite_sha256"])}</code></footer>
</body></html>"""
