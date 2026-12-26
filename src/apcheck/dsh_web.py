"""Isolated Windows DSH WebUI drill. No account, external profile or signing key."""

from __future__ import annotations

import os
import re
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from .host_plan import MODULES, Plan
from .isolation import Failure

ADDRESS = re.compile(rb"http://127\.0\.0\.1:\d{1,5}/\S+(?=\s)")


def _observe(pipe, addresses, ready):
    # Drain continuously. Never persist output or expose the ephemeral login address.
    buf = bytearray()
    try:
        while chunk := pipe.read1(8192):
            if len(buf) >= 65536 or addresses:
                continue
            buf.extend(chunk)
            match = ADDRESS.search(buf)
            if match and len(match[0]) < 4096:
                addresses.append(match[0].decode("ascii"))
                ready.set()
    finally:
        ready.set()


@contextmanager
def _web(exe, base, modules, env):
    command = [
        exe,
        "--expose-internals",
        modules / "dsh-desktop-host/lib/cli.js",
        "web",
        "--host",
        "127.0.0.1",
        "--port",
        "0",
        "--no-open",
    ]
    with subprocess.Popen(
        command,
        cwd=base / "web-project",
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proc:
        addresses: list[str] = []
        ready = threading.Event()
        reader = threading.Thread(target=_observe, args=(proc.stdout, addresses, ready), daemon=True)
        reader.start()
        try:
            if not ready.wait(timeout=45):
                raise Failure("timeout")
            if proc.poll() is not None or not addresses:
                raise Failure("unexpected-exit")
            yield addresses[0]
            if proc.poll() is not None:
                raise Failure("unexpected-exit")
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise Failure("cleanup-failed") from None
            reader.join(timeout=3)


def _row(page, n: int):
    # The row also contains a changing, numeric age. Match only its child title.
    return page.get_by_role("treeitem").filter(has=page.get_by_text(f"APCheck sample {n}", exact=True))


def _verify(page, n, expect):
    page.locator(f"#dsh-session-panel-toggle-apcheck-isolated-{n}").wait_for()
    panels = page.locator('[id^="dsh-session-panel-toggle-apcheck-isolated-"]:visible')
    expect(panels).to_have_count(1)
    expect(_row(page, n)).to_have_attribute("aria-selected", "true")
    expect(page.get_by_role("treeitem", selected=True)).to_have_count(1)
    page.get_by_text(f"{n} 轮 {n} 步", exact=True).wait_for()
    page.get_by_text(f"Local answer {n} marker {n}", exact=True).wait_for()
    composer = page.get_by_role("textbox", name=re.compile("^发消息或创建任务"))
    expect(composer).to_be_editable()
    editable = composer.get_attribute("contenteditable")
    if editable in ("", "true", "plaintext-only"):
        if composer.text_content() != "":
            raise Failure("unsafe-state")
    elif composer.input_value() != "":
        raise Failure("unsafe-state")
    expect(_row(page, n)).to_have_count(1)


def _segment(rows, n: int) -> int:
    """Verify every loaded question and answer, including their order and the actual tail."""
    if not rows or len(rows) % 2 or len(rows) > 2 * n:
        raise Failure("history-changed")
    first = n + 1 - len(rows) // 2
    for i, (turn, role, text) in enumerate(rows):
        index = first + i // 2
        expected = (
            ("user", f"Local fixture {n} question {index}")
            if i % 2 == 0
            else ("assistant-step", f"Local answer {n} marker {index}")
        )
        if turn != str(index) or (role, text) != expected:
            raise Failure("history-changed")
    return first


def _transcript(page, n: int, expect, *, expand: bool):
    """Use normal scrolling to request older pages. No direct calls to the session store."""
    flow = page.locator("[data-chat-flow]:visible")
    expect(flow).to_have_count(1)
    tail = page.get_by_text(f"Local answer {n} marker {n}", exact=True)
    messages = flow.locator(
        '[data-chat-flow-kind="user"]:visible, [data-chat-flow-kind="assistant-step"]:visible'
    )
    previous = n + 1
    while True:
        rows = messages.evaluate_all(
            r"""els => els.map(el => {
                const role = el.dataset.chatFlowKind;
                let text = el.innerText.trim();
                if (role === "user") text = text.replace(/\n\d{2}:\d{2}$/, "");
                return [el.dataset.chatTurn, role, text];
            })"""
        )
        first = _segment(rows, n)
        if first >= previous:
            raise Failure("history-changed")
        if not expand or first == 1:
            break
        if previous == n + 1:
            tail.hover()
        previous = first
        page.mouse.wheel(0, -2 * flow.evaluate("el => el.scrollHeight"))
        flow.get_by_text(f"Local answer {n} marker {first - 1}", exact=True).wait_for()
    if expand and previous != n + 1:
        tail.scroll_into_view_if_needed()
        expect(tail).to_be_in_viewport()


def _exercise(browser, url, long, mark, expect):
    address = urlsplit(url)
    if (
        address.scheme != "http"
        or address.hostname != "127.0.0.1"
        or not address.port
        or address.netloc != f"127.0.0.1:{address.port}"
    ):
        raise Failure("unsafe-state")
    origin = "http://" + address.netloc + "/"
    context = browser.new_context(service_workers="block", locale="zh-CN")
    try:
        context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin) else r.abort())
        context.route_web_socket(
            re.compile(r"^(?!ws://" + re.escape(address.netloc) + "/)"), lambda sock: sock.close()
        )
        page = context.new_page()
        page.set_default_timeout(45000)
        page.goto(url, wait_until="domcontentloaded")
        mark("initialize")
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
        for phase, n in (("restore", long), ("switch", 3), ("return", long)):
            mark(phase)
            row = _row(page, n)
            # A fresh profile populates its title projection cache on first open.
            if row.count() == 0:
                row = rows.filter(has_text=re.compile("^未命名")).first
            row.click()
            _verify(page, n, expect)
            if phase == "restore":
                mark("history")
            _transcript(page, n, expect, expand=phase != "return")
            if phase == "restore":
                _verify(page, n, expect)
        mark("reload")
        page.reload()
        _verify(page, long, expect)
        _transcript(page, long, expect, expand=False)
        expect(_row(page, 3)).to_have_count(1)
    finally:
        context.close()


def run(plan: Plan, root: Path, mark):
    # The optional browser dependency stays out of normal CLI imports and plan mode.
    from importlib import import_module

    api = import_module("playwright.sync_api")
    exe = Path(plan.path)
    modules = exe.parent / MODULES
    base = root / "sample"
    env = dict(os.environ, DSH_HOME=str(base / "web-framed"), ELECTRON_RUN_AS_NODE="1")
    mark("seed")
    subprocess.run(
        [
            exe,
            "--expose-internals",
            Path(__file__).with_name("seed-dsh.mjs"),
            modules,
            base,
            str(plan.request.turns),
        ],
        env=env,
        check=True,
        timeout=45,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    with api.sync_playwright() as pw:
        for cycle in range(1, plan.request.cycles + 1):
            mark("launch")
            with _web(exe, base, modules, env) as url:
                browser = pw.chromium.launch(executable_path=plan.browser)
                try:
                    _exercise(browser, url, plan.request.turns, mark, api.expect)
                except api.TimeoutError:
                    raise Failure("timeout") from None
                except AssertionError:
                    raise Failure("history-changed") from None
                finally:
                    browser.close()
            mark("cleanup", cycle=cycle)
