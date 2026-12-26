"""Synthetic recovery drill with actual browser restarts. Never issue compatibility evidence."""

from __future__ import annotations

import argparse
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module

import psutil

from apcheck.automation import Plan, SessionDriver
from apcheck.collector import PHASES
from apcheck.webdriver import BrowserPort

HTML = b"""<!doctype html><meta charset=utf-8><title>Local test host</title>
<main data-apcheck=shell data-activity=idle data-ready=yes data-sent=0>
<aside><button type=button data-apcheck=thread data-id=one aria-current=true>Original</button>
<button type=button data-apcheck=thread data-id=two>Alternate</button></aside>
<section data-apcheck=history data-id=one data-turns=156>
<p data-apcheck=last data-revision=a>Local synthetic response</p></section>
<span data-apcheck=plugin data-id=fixture>Enabled</span>
<span data-apcheck=tool data-id=lookup>Lookup</span>
<textarea data-apcheck=input></textarea>
</main><script>
for (const el of document.querySelectorAll('button')) el.onclick=()=>{
  for(const item of document.querySelectorAll('button')) item.setAttribute('aria-current',String(item===el));
  document.querySelector('section').dataset.id=el.dataset.id;
  document.querySelector('p').textContent=el.dataset.id==='one'?'Local synthetic response':'Another reply';
};
</script>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(HTML)))
        self.end_headers()
        self.wfile.write(HTML)

    def log_message(self, *_):
        pass


def drill(playwright, engine, channel, url):
    process = psutil.Process()
    browser = None
    page = None
    pid = 0

    def current():
        return page, pid

    def launch(previous):
        nonlocal browser, page, pid
        assert pid == previous
        if browser:
            old = psutil.Process(pid)
            browser.close()
            assert not old.is_running()
        known = set(process.children(recursive=True))
        browser = getattr(playwright, engine).launch(headless=True, channel=channel)
        children = set(process.children(recursive=True)) - known
        roots = [p for p in children if p.is_running() and p.parent() in known]
        if len(roots) != 1:
            raise RuntimeError("expected one new browser root")
        pid = roots[0].pid
        page = browser.new_page()
        page.route("**/*", lambda route: route.continue_() if route.request.url == url else route.abort())
        page.goto(url)

    try:
        launch(0)
        plan = Plan("one", "two", "fixture", frozenset({"lookup"}), interval=0.025, timeout=4)
        port = BrowserPort(url, current, launch)
        driver = SessionDriver(port, plan)
        results = [driver.observe(phase) for phase in PHASES]
        assert results[-1]["no_message"] and results[-1]["last"] == results[0]["last"]
        clean = port.sample()
        page.locator("p").evaluate("el=>el.textContent='different text, same revision'")
        assert clean != port.sample()
        page.locator("textarea").fill("unsent")
        try:
            port.select(clean, "two")
        except ValueError:
            pass
        else:
            raise AssertionError("draft was not protected")
        assert page.locator("section").get_attribute("data-id") == "one"
        print(
            engine,
            channel,
            browser.version,
            "synthetic restart, switch, return, mutation and draft checks OK",
        )
    finally:
        if browser:
            browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("chromium", "firefox", "webkit"), default="chromium")
    parser.add_argument("--channel", choices=("msedge", "chrome"))
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with import_module("playwright.sync_api").sync_playwright() as pw:
                drill(pw, args.engine, args.channel, f"http://127.0.0.1:{server.server_port}/")
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    main()
