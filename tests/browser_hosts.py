"""Synthetic DSH selector regressions, executed inside Chromium without a host or network."""

import argparse

from playwright.sync_api import Error, expect, sync_playwright

from apcheck.dsh_web import _transcript, _verify
from apcheck.isolation import Failure


def row(n: int, selected: bool) -> str:
    return (
        f'<div role="treeitem" aria-selected="{str(selected).lower()}">'
        f"<span>APCheck sample {n}</span><small>5</small></div>"
    )


def panel(n: int, *, last: int | None = None) -> str:
    return (
        f'<button id="dsh-session-panel-toggle-apcheck-isolated-{n}">menu</button>'
        f"<span>{n} 轮 {n} 步</span><p>Local answer {last or n} marker {n}</p>"
    )


def input_box(value: str = "", *, editable: bool = True) -> str:
    disabled = "" if editable else "readonly"
    return f'<input aria-label="发消息或创建任务" value="{value}" {disabled}>'


def editor(text: str = "") -> str:
    return f'<div role="textbox" aria-label="发消息或创建任务" contenteditable="true">{text}</div>'


def check(page):
    both = row(32, True) + row(3, False)
    active = both + panel(32)
    for n, body in (
        (32, active + input_box()),
        (3, row(32, False) + row(3, True) + panel(3) + editor()),
        (32, active + "<div hidden>" + panel(3) + "</div>" + editor()),
    ):
        page.set_content(body, wait_until="domcontentloaded")
        _verify(page, n, expect)
    failures = {
        "selection stayed behind": row(32, False) + row(3, True) + panel(32) + input_box(),
        "dual selection": row(32, True) + row(3, True) + panel(32) + editor(),
        "stale panel": active + panel(3) + input_box(),
        "wrong reply": both + panel(32, last=3) + input_box(),
        "reply absent": both + panel(32).replace("Local answer", "stale") + input_box(),
        "title prefix": row(320, True) + panel(32) + input_box(),
        "duplicate title": active + row(32, False) + input_box(),
        "duplicate composer": active + input_box() + editor(),
        "readonly editor": active + input_box(editable=False),
        "prefilled input": active + input_box("synthetic draft"),
        "prefilled editor": active + editor("synthetic draft"),
    }
    for case, body in failures.items():
        # A cold browser can take seconds to prepare its fonts and document on
        # a shared runner. Only shorten negative assertions on a ready fixture.
        page.set_content(body, wait_until="domcontentloaded")
        before = page.content()
        page.set_default_timeout(1000)
        expect.set_options(timeout=1000)
        try:
            _verify(page, 32, expect)
        except (Error, AssertionError, Failure):
            assert not page.is_closed() and before == page.content(), case
        else:
            raise AssertionError(f"false pass for {case}")
        finally:
            page.set_default_timeout(30000)
            expect.set_options(timeout=5000)
    print(f"WebUI observations: 3 valid states accepted, {len(failures)} invalid states rejected")


def check_history(page):
    def turns(start=1, end=32):
        return "".join(
            f'<div data-chat-flow-kind="user" data-chat-turn="{i}">Local fixture 32 question {i}<br>14:27</div>'
            f'<div data-chat-flow-kind="assistant-step" data-chat-turn="{i}">Local answer 32 marker {i}</div>'
            for i in range(start, end + 1)
        )

    def show(html):
        page.set_content(f"<main data-chat-flow>{html}</main>")

    show(turns(8))
    _transcript(page, 32, expect, expand=False)
    show(turns())
    _transcript(page, 32, expect, expand=True)
    for html in (
        turns(1, 14) + turns(16),
        turns(1, 14) + turns(14),
        turns(1, 14) + turns(16, 16) + turns(15, 15) + turns(17),
        turns().replace("answer 32 marker 7", "answer 3 marker 7"),
        turns().replace("question 17", "question 99"),
        turns() + turns(1, 1),
    ):
        show(html)
        try:
            _transcript(page, 32, expect, expand=True)
        except Failure as exc:
            assert str(exc) == "history-changed"
        else:
            raise AssertionError("incorrect or out-of-order WebUI history accepted")
    print("WebUI transcript: complete and partial views accepted, 6 history changes rejected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", help="e.g. msedge or chrome, default is Playwright Chromium")
    opts = parser.parse_args()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=opts.channel)
        try:
            page = browser.new_page(offline=True, locale="zh-CN")
            check(page)
            check_history(page)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
