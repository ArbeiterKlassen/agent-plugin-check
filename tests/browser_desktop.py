"""Manual isolated workbench acceptance. Requires Playwright and an installed browser."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import threading
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from apcheck.catalog import Catalog
from apcheck.core import Target, assess
from apcheck.desktop import serve

START = datetime(2026, 3, 10, 4, 30, tzinfo=timezone.utc)


def save(parent, folder, name, data, n):
    path = parent / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    stamp = (START + timedelta(days=n)).timestamp()
    os.utime(path, (stamp, stamp))


def audit(base, n, *, gate="error", count=0):
    root = base / "sources" / str(n)
    plugin = root / "atlas-preview"
    plugin.mkdir(parents=True)
    (plugin / "package.json").write_text(json.dumps({"name": plugin.name, "version": f"1.{n}.0"}))
    if n != 4:
        (plugin / ".mcp.json").write_text("{}")
    (plugin / "entry.py").write_text("answer = 42" if n == 4 else "\n" * n + "print('incomplete'")
    for i in range(count):
        (plugin / f"worker-{i}.py").write_text("answer =")
    if n == 5:
        (plugin / "legacy.py").write_text("answer =")
    if n == 6:
        (plugin / "renderer.py").write_text("answer =")
    peer = root / "atlas-tools"
    peer.mkdir()
    (peer / "package.json").write_text('{"name":"atlas-tools","version":"2.1"}')
    (peer / "main.py").write_text("answer =")
    report = assess([Target(plugin), Target(peer)], gate=gate, fingerprint=True)
    if n == 2:
        report["findings"][0]["message"] = "Example <b>plain text</b>"
    return report


def run_info(schema, n, status):
    return dict(
        schema="apcheck." + schema + "/1",
        version="0.8.0",
        status=status,
        started_utc=(START + timedelta(days=n)).isoformat(),
    )


def host_data(n):
    rows = []
    for host, version, driver, scope, outcome, duration in [
        ("dsh", "0.3.0-rc.3", "dsh-web", "web-ui", "fail" if n == 2 else "pass", 1400 + n * 145),
        ("codex", "2.0.0", "codex-stdio", "app-server", "skipped" if n == 4 else "pass", 650 + n * 46),
    ]:
        state = "planned" if n == 1 else outcome
        rows.append(
            dict(
                host=host,
                host_version=version,
                driver=driver,
                scope=scope,
                status=state,
                phase={"fail": "restore", "pass": "complete"}.get(state, "preflight"),
                reason={
                    "fail": "history-changed",
                    "skipped": "missing-dependency",
                    "pass": "verified",
                    "planned": "ready",
                }[state],
                duration_ms=duration if state in ("pass", "fail") else 0,
                cycles=2,
                completed_cycles={"pass": 2, "fail": 1}.get(state, 0),
                turns=128,
                timeout_s=240,
                plan_sha256="b" * 64,
                private_marker="fixture-should-be-absent",
            )
        )
    totals = dict(
        planned=2,
        completed=0 if n == 1 else 1 if n == 4 else 2,
        passed=[0, 1, 2, 1][n - 1],
        failed=int(n == 2),
        skipped=int(n == 4),
    )
    return dict(
        **run_info("hosts", n, ["planned", "fail", "pass", "incomplete"][n - 1]), summary=totals, runs=rows
    )


def performance_data(n):
    measurements = [
        dict(
            probe="parse",
            metric="growth_mib",
            statistic="median",
            samples=6,
            value=n - 1.5,
            baseline=0,
            delta=n - 1.5,
            tolerance=0.25,
            status="pass" if n == 1 else "regression",
        ),
        dict(
            probe="parse",
            metric="cpu_ms",
            statistic="p95",
            samples=2,
            value=None,
            baseline=None,
            delta=None,
            tolerance=None,
            status="insufficient",
        ),
    ]
    return dict(
        **run_info("benchmark", n, "insufficient" if n == 1 else "regression"),
        run_id=f"{n:032x}",
        suite_sha256="1" * 64,
        runtime_sha256="2" * 64,
        inputs_sha256="3" * 64,
        revision=f"build-{n}",
        lane="portable",
        workload="office",
        jobs=1,
        warmup_ms=150,
        policy={"discard_rounds": 0},
        counter="handles",
        comparisons=measurements,
        summary=dict(planned=6, completed=6, probes=1, regressions=int(n > 1), insufficient=1),
    )


def populate(base):
    reports, nested = base / "reports", base / "second"
    for n, count in enumerate([4, 3, 1, 0, 1, 2], start=1):
        save(reports, f"build-{n}", "report.json", audit(base, n, count=count), n + 10)
    save(reports, "policy", "report.json", audit(base, 7, gate="review"), 8)
    save(reports, "partial", "report.json", audit(base, 8, count=30), 7)
    save(nested, "build-9", "report.json", audit(base, 9), 9)
    contradictory = dict(audit(base, 10), status="pass")
    save(nested, "broken", "report.json", contradictory, 6)
    for n in range(1, 5):
        save(reports, f"run-{n}", "hosts.json", host_data(n), n)
    for n in range(1, 4):
        save(reports, f"bench-{n}", "benchmark.json", performance_data(n), n)
    for n in range(1, 3):
        data = dict(
            **run_info("soak", n, "fail" if n == 1 else "pass"),
            suite_sha256="f" * 64,
            interrupted=False,
            deadline_exceeded=False,
            counter="handles",
            plan=dict(jobs=1, rounds=1, warmup_ms=0, seconds=15, recover=False),
            summary=dict(planned=1, completed=1, skipped=0, failed=int(n == 1), retries=0, recovered=0),
            runs=[
                dict(
                    worker=1,
                    cycle=1,
                    name="parse",
                    kind="command",
                    passed=n == 2,
                    reason="" if n == 2 else "exit 1",
                )
            ],
        )
        save(reports, f"batch-{n}", "soak.json", data, n)
    # Newly copied files and recomputed benchmark rows do not constitute fresh runs.
    save(reports, "host-copy", "hosts.json", host_data(3), 0)
    save(reports, "recomputed", "benchmark.json", dict(performance_data(2), revision="copy"), 0)
    return Catalog((reports, nested), plugins=(base / "sources" / "6" / "atlas-preview",), detail_limit=18)


def snapshot(root):
    """Include new/removed files and modification times, so rewritten bytes also break the check."""
    return {
        path.relative_to(root): (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).digest())
        for path in root.rglob("*")
        if path.is_file()
    }


def verify(page, out):
    def shot(name):
        # A jump can expose content-visibility:auto rows between compositor frames.
        page.evaluate("() => new Promise(ok => requestAnimationFrame(() => requestAnimationFrame(ok)))")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if out:
            page.screenshot(path=out / (name + ".png"), full_page=False)

    def category(kind):
        page.locator(f'button[data-kind="{kind}"]').click()

    def find(query):
        page.locator("#query").fill(query)

    history = page.locator("#history button")
    shown = page.locator("#details")
    trend = shown.get_by_role("slider")
    expect(history).to_have_count(21)
    expect(page.locator("#baseline option")).to_have_count(6)
    expect(page.locator("#details .track rect")).to_have_count(6)
    expect(page.locator("#details .selected-tick")).to_have_count(1)
    expect(trend).to_have_attribute("aria-valuenow", "6")
    assert not page.url.endswith("#") and not urlsplit(page.url).fragment
    assert "fixture-should-be-absent" not in page.locator("body").inner_text()
    shot("audit")
    trend.press("Home")
    expect(trend).to_have_attribute("aria-valuenow", "1")
    trend.press("ArrowRight")
    expect(trend).to_have_attribute("aria-valuenow", "2")
    page.get_by_text("设为对照", exact=True).click()
    expect(page.locator("#baseline")).to_have_value("3")
    page.select_option("#baseline", "0")
    page.locator('[data-measure="blockers"]').click()
    expect(trend).to_have_attribute("aria-valuenow", "6")
    page.get_by_text("定位问题 ↓", exact=True).click()
    expect(page.locator("#issue-query")).to_be_focused()
    for mode, count in [("appeared", 2), ("absent", 1), ("same", 2), ("changed", 1)]:
        page.locator(f'[data-scope="{mode}"]').click()
        expect(page.locator(".finding")).to_have_count(count)
    page.locator(".finding summary").click()
    expect(page.locator(".issue-body")).to_have_count(2)
    page.locator("#issue-query").fill("entry.py:7")
    expect(page.locator(".finding")).to_have_count(1)
    page.locator("#language").click()
    expect(page.locator("#issue-query")).to_have_value("entry.py:7")
    expect(page.locator("[data-scope=changed]")).to_have_attribute("aria-pressed", "true")
    page.locator("#language").click()
    page.locator("#issue-query").fill("never-matches")
    expect(page.locator(".finding")).to_have_count(0)
    page.get_by_text("清除筛选", exact=True).click()
    page.select_option("#issue-state", "blocking")
    expect(page.locator(".finding")).to_have_count(4)
    page.select_option("#target", "1")
    expect(page.locator(".finding")).to_have_count(1)
    page.select_option("#target", "0")
    expect(page.locator("#issue-state")).to_have_value("blocking")
    page.select_option("#baseline", "")
    expect(page.locator("#issue-scope button")).to_have_count(2)
    page.select_option("#baseline", "1")
    page.select_option("#action", "retest")
    expect(page.locator("#pending")).to_have_text("1")
    page.locator("#refresh").click()
    expect(page.locator("#refresh")).to_be_enabled()
    expect(page.locator("#action")).to_have_value("retest")
    page.locator("#plan summary").click()
    with page.expect_download() as downloaded:
        page.locator("#export").click()
    plan = json.loads(downloaded.value.path().read_bytes())
    assert plan["schema"] == "apcheck.plan/1" and len(plan["decisions"]) == 1
    assert plan["decisions"][0]["action"] == "retest" and "findings" not in plan["decisions"][0]
    page.locator("#plan summary").click()
    find("partial")
    expect(history).to_have_count(1)
    expect(page.locator("#action")).to_have_count(0)
    expect(trend).to_have_count(0)
    find("broken/report")
    expect(history).to_have_count(1)
    expect(shown).to_contain_text("原判通过 · 需复核")
    expect(shown).to_contain_text("计数或判定与明细不一致")
    expect(shown.locator(".badge.ok")).to_have_count(0)
    expect(page.locator("#action")).to_have_count(0)
    expect(trend).to_have_count(0)
    find("build-2/report")
    expect(shown).to_contain_text("Example <b>plain text</b>")
    find("build-4/report")
    expect(shown).to_contain_text("本次未列出该插件的问题")
    expect(page.locator("[data-scope=absent]")).to_have_attribute("aria-pressed", "true")
    expect(page.locator(".finding")).to_have_count(3)
    page.get_by_text("查看整份报告的阻断项", exact=False).click()
    expect(page.locator(".finding")).to_have_count(1)
    expect(page.locator(".finding")).to_contain_text("atlas-tools")
    find("")
    category("benchmark")
    expect(history).to_have_count(4)
    expect(page.locator(".track rect")).to_have_count(3)
    shot("benchmark")
    page.select_option("#metric", "1")
    expect(trend).to_have_count(0)
    category("soak")
    expect(trend).to_have_count(1)
    category("hosts")
    expect(history).to_have_count(5)
    expect(page.locator(".track rect")).to_have_count(2)
    expect(shown).to_contain_text("history-changed")
    expect(shown).to_contain_text("完成轮数 2 / 2")
    expect(shown).to_contain_text("合成历史 128 轮")
    expect(shown).to_contain_text("超时 240 s")
    expect(shown).not_to_contain_text("fixture-should-be-absent")
    find("run-4/hosts")
    expect(history).to_have_count(1)
    page.get_by_text("查看失败记录", exact=True).click()
    expect(shown).to_contain_text("run-2/hosts.json")
    expect(shown).to_contain_text("历史一致性检查未通过")
    expect(shown).to_contain_text("完成轮数 1 / 2")
    expect(page.locator(".driver").first).to_be_focused()
    expect(history).to_have_count(5)
    history.first.click()
    page.locator(".driver").nth(1).click()
    expect(shown).to_contain_text("missing-dependency")
    expect(shown).to_contain_text("缺少依赖")
    expect(shown).to_contain_text("完成轮数 0 / 2")
    expect(shown).to_contain_text("本次未计入")
    page.locator("#language").click()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    expect(shown).to_contain_text("Same-plan runs")
    page.locator("#theme").click()
    shot("hosts-dark")
    page.set_viewport_size({"width": 390, "height": 850})
    page.locator("#details").scroll_into_view_if_needed()
    shot("hosts-mobile")
    page.locator("#language").click()
    page.locator("#theme").click()
    category("audit")
    page.locator(".findings").evaluate("el => el.scrollIntoView({block:'start'})")
    shot("findings-mobile")
    assert page.locator(".finding > .issue-body").evaluate_all(
        "els => els.length && els.every(el => el.getBoundingClientRect().top>=innerHeight || "
        "el.checkVisibility({contentVisibilityAuto:true}))"
    )
    page.locator("#attention").check()
    page.set_viewport_size({"width": 320, "height": 720})
    shot("narrow")
    page.reload()
    expect(history).to_have_count(21)
    expect(page.locator("#pending")).to_have_text("0")
    category("hosts")
    find("no matching report")
    page.locator("#attention").check()
    expect(history).to_have_count(0)
    page.locator("#scan").click()
    expect(history).to_have_count(22)
    expect(shown).to_contain_text("临时复查不加入历史")
    expect(trend).to_have_count(0)
    expect(page.locator("#query")).to_have_value("")
    expect(page.locator("#attention")).not_to_be_checked()
    page.locator("#refresh").click()
    expect(history).to_have_count(21)
    expect(trend).to_have_count(1)


def run(channel, output):
    if output:
        output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        server, url = serve(populate(root))
        before = snapshot(root)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            errors, external = [], []
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel=channel)
                try:
                    page = browser.new_page(
                        locale="zh-CN",
                        viewport={"width": 1440, "height": 980},
                        color_scheme="light",
                        timezone_id="Asia/Shanghai",
                        service_workers="block",
                    )
                    page.on("pageerror", lambda e: errors.append(type(e).__name__))
                    origin = url.split("#")[0]

                    def route(request):
                        if request.request.url.startswith(origin):
                            request.continue_()
                        else:
                            external.append(True)
                            request.abort()

                    page.route("**/*", route)
                    page.set_default_timeout(12000)
                    page.goto(url)
                    verify(page, output)
                    # In privacy mode the explicit launch link still opens the console,
                    # but refreshing the tab without the fragment must fail closed.
                    page.add_init_script(
                        "Object.defineProperty(window,'sessionStorage',{get(){throw new Error()}})"
                    )
                    page.goto("about:blank")
                    page.goto(url)
                    expect(page.locator("#history button")).to_have_count(21)
                    assert not urlsplit(page.url).fragment
                    page.reload()
                    expect(page.locator("#sync")).to_contain_text("读取失败")
                    expect(page.locator("#history button")).to_have_count(0)
                    assert snapshot(root) == before
                    assert not errors and not external
                    print(
                        "OK",
                        channel,
                        browser.version,
                        "21 synthetic reports, 4 views, scan, private mode, no fixture changes or off-origin requests",
                    )
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default="msedge")
    parser.add_argument("--screenshots", type=Path, help="new local directory for synthetic screenshots")
    args = parser.parse_args()
    try:
        run(args.channel, args.screenshots)
    except Exception as error:
        # Keep launch credentials out of Playwright tracebacks.
        trace = [f.lineno for f in traceback.extract_tb(error.__traceback__) if f.filename == __file__]
        raise SystemExit(f"Browser check failed at {trace} ({type(error).__name__})") from None
