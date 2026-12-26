"""Isolated Windows DSH WebUI drill. No account, external profile or signing key."""

import argparse
import os
import re
import subprocess
import tempfile
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


@contextmanager
def web(base, install, modules, env):
    entry = modules / "dsh-desktop-host/lib/cli.js"
    command = [
        install / "DeepSeek Harness.exe",
        "--expose-internals",
        entry,
        "web",
        "--host",
        "127.0.0.1",
        "--port",
        "0",
        "--no-open",
    ]
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(
            command,
            cwd=base / "web-project",
            env=dict(env, ELECTRON_RUN_AS_NODE="1"),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            for _ in range(240):
                if proc.poll() is not None:
                    raise RuntimeError("web exited")
                log.seek(0)
                data = log.read(65536)
                match = re.search(rb"http://127\.0\.0\.1:\d+/\S+(?=\s)", data)
                if match:
                    yield match[0].decode()
                    return
                time.sleep(0.125)
            raise TimeoutError("web not ready")
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)


def verify(page, n):
    page.locator(f"#dsh-session-panel-toggle-apcheck-isolated-{n}").wait_for()
    page.get_by_text(f"{n} 轮 {n} 步", exact=True).wait_for()
    page.get_by_text(f"Local answer {n} marker {n}", exact=True).wait_for()
    composer = page.get_by_role("textbox", name=re.compile("^发消息或创建任务"))
    expect(composer).to_be_editable()
    expect(composer).to_have_text("")
    expect(page.get_by_role("treeitem").filter(has_text=f"APCheck sample {n}")).to_have_count(1)


def exercise(browser, url):
    origin = "http://" + urlsplit(url).netloc + "/"
    context = browser.new_context(service_workers="block")
    page = None
    try:
        context.route(
            "**/*",
            lambda route: route.continue_() if route.request.url.startswith(origin) else route.abort(),
        )
        page = context.new_page()
        page.set_default_timeout(45000)
        page.goto(url)
        # A fresh profile may need to populate the title projection cache on first open.
        preview = page.get_by_text("预览版说明", exact=True)
        login = page.get_by_text("开始使用", exact=True)
        preview.or_(login).first.wait_for()
        if preview.is_visible():
            page.get_by_text("继续", exact=True).click()
            login.wait_for()
        page.keyboard.press("Escape")
        expect(login).not_to_be_visible()
        rows = page.get_by_role("treeitem")
        rows.filter(has_text="Local drill").wait_for()
        for n in (128, 3, 128):
            row = rows.filter(has_text=f"APCheck sample {n}")
            if row.count() == 0:
                row = rows.filter(has_text=re.compile("^未命名")).first
            row.click()
            verify(page, n)
        page.reload()
        verify(page, 128)
        expect(rows.filter(has_text="APCheck sample 3")).to_have_count(1)
    except Exception:
        # Diagnostics deliberately exclude addresses, markup and session contents.
        if page is not None and not page.is_closed():
            print(
                "WebUI state",
                page.locator("body").count(),
                page.get_by_role("treeitem").count(),
                page.get_by_role("textbox").count(),
            )
        raise
    finally:
        context.close()


def run(install, channel):
    modules = install / "resources/app/dsh/node_modules/@deepseek-ai"
    safe = set(
        "PATH SYSTEMROOT USERPROFILE PROGRAMDATA WINDIR TEMP TMP APPDATA LOCALAPPDATA COMSPEC PATHEXT PROGRAMFILES PROGRAMFILES(X86) HOMEDRIVE HOMEPATH OS PROCESSOR_ARCHITECTURE NUMBER_OF_PROCESSORS".split()
    )
    with tempfile.TemporaryDirectory() as work:
        base = Path(work) / "sample"
        env = {k: v for k, v in os.environ.items() if k.upper() in safe}
        env.update(DSH_HOME=str(base / "web-framed"), NO_COLOR="1")
        subprocess.run(
            ["node", Path(__file__).with_name("seed-dsh.mjs"), modules, base],
            env=env,
            check=True,
            timeout=30,
        )
        with sync_playwright() as pw:
            for cycle in (1, 2):
                with web(base, install, modules, env) as url:
                    browser = pw.chromium.launch(channel=channel)
                    try:
                        exercise(browser, url)
                    finally:
                        browser.close()
                print(f"WebUI cycle {cycle} passed, 128 / 3 / 128 / reload")


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--install", type=Path, required=True)
    args.add_argument("--channel", default="msedge")
    opts = args.parse_args()
    try:
        run(opts.install.resolve(strict=True), opts.channel)
    except Exception as error:
        # Never log a Playwright traceback containing the temporary login URL.
        lines = [f.lineno for f in traceback.extract_tb(error.__traceback__) if f.filename == __file__]
        line = lines[-1] if lines else "unknown"
        raise SystemExit(f"WebUI drill failed at line {line} ({type(error).__name__})") from None
