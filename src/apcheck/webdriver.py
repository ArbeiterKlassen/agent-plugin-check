"""Browser driver for a trusted, instrumented test shell. No browser dependency at import."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from .automation import Frame

# Keep the entire check-and-click in one browser task. Only the shell owns these markers.
_READ = r"""async ({url, expected, target}) => {
  const fail = () => { throw Error("invalid host controls") };
  if (location.href !== url || window !== window.top) fail();
  const all = (root, key) => [...root.querySelectorAll('[data-apcheck="'+key+'"]')];
  const visible = el => {
    const css = getComputedStyle(el);
    return el.getClientRects().length > 0 && css.visibility === 'visible' &&
      css.display !== 'none' && !el.closest('[hidden],[inert],[aria-hidden=true]');
  };
  const once = (root, key) => {
    const nodes = all(root, key);
    if (nodes.length !== 1 || !visible(nodes[0])) fail();
    return nodes[0];
  };
  const shell = once(document, 'shell');
  if (labelReady(shell) === 'loading') {
    if (all(shell,'error').some(visible) || document.querySelector('dialog[open]')) fail();
    return null;
  }
  function labelReady(el) { return el.getAttribute('data-ready'); }
  const reply = () => {
    const node = once(once(shell,'history'),'last');
    return JSON.stringify([node.getAttribute('data-revision'),node.innerText]);
  };
  const before = reply();
  const raw = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(before));
  const digest = Array.from(new Uint8Array(raw), b=>b.toString(16).padStart(2,'0')).join('');
  if (location.href !== url || shell !== once(document,'shell') || reply() !== before) fail();
  const label = (el,key) => {
    const value = el.getAttribute('data-'+key);
    if (!value || value.trim() !== value) fail();
    return value;
  };
  const integer = (el,key) => {
    const s = label(el,key);
    if (!/^(0|[1-9]\d*)$/.test(s) || !Number.isSafeInteger(+s)) fail();
    return +s;
  };
  if (all(shell,'error').some(visible) || document.querySelector('dialog[open]')) fail();
  const editor = once(shell,'input');
  if (!(editor instanceof HTMLTextAreaElement) || editor.value || label(shell,'activity') !== 'idle') fail();
  if (label(shell, 'ready') !== 'yes') return null;
  const items = all(shell,'thread').filter(visible);
  if (!items.every(e => e instanceof HTMLButtonElement && e.type === 'button' && !e.form &&
        !e.disabled && !e.closest('[aria-disabled=true],a'))) fail();
  const sidebar = items.map(el=>label(el,'id')).sort();
  const tools = all(shell,'tool').filter(visible).map(el=>label(el,'id')).sort();
  const current = items.filter(e => e.getAttribute('aria-current') === 'true');
  if (current.length !== 1 || new Set(sidebar).size !== sidebar.length ||
      new Set(tools).size !== tools.length) fail();
  const history = once(shell, 'history');
  const thread = label(history, 'id');
  const last = once(history, 'last');
  if (thread !== label(current[0], 'id') || !last.innerText.trim() || !label(last,'revision')) fail();
  const result = {
    thread, last:digest, turns:integer(history,'turns'),
    sidebar, editable:!editor.matches(':disabled') && !editor.readOnly &&
       editor.getAttribute('aria-readonly') !== 'true',
    idle:true, draft_empty:true, no_errors:true, plugin:label(once(shell,'plugin'),'id'),
    tools, sent:integer(shell,'sent')
  };
  if (target !== null) {
    for (const k of Object.keys(result)) if (JSON.stringify(result[k]) !== JSON.stringify(expected[k])) fail();
    const choices = items.filter(e=>label(e,'id')===target);
    if (choices.length !== 1 || thread === target || !result.editable) fail();
    choices[0].click();
  }
  return result;
}"""


class BrowserPort:
    """Supply a pinned Playwright Page, its real main PID and a trusted relaunch callback."""

    def __init__(self, url: str, current: Callable[[], tuple[Any, int]], relaunch: Callable[[int], None]):
        loc = urlsplit(url)
        if loc.scheme != "http" or loc.hostname not in ("127.0.0.1", "::1") or not loc.port:
            raise ValueError("use a dedicated loopback test origin")
        if loc.username is not None or loc.password is not None or loc.query or loc.fragment:
            raise ValueError("do not place credentials or parameters in the test URL")
        self.url = url
        self.current = current
        self.relaunch = relaunch

    def _read(self, expected: Frame | None = None, target: str | None = None) -> Frame | None:
        page, pid = self.current()
        if page.url != self.url or (expected and pid != expected.pid):
            raise ValueError("host changed")
        compare = None
        if expected is not None:
            compare = dict(vars(expected), sidebar=sorted(expected.sidebar), tools=sorted(expected.tools))
        try:
            row = page.evaluate(_READ, {"url": self.url, "expected": compare, "target": target})
        except Exception:
            raise ValueError("cannot read trusted browser controls") from None
        if row is None:
            return None
        for key in ("tools", "sidebar"):
            row[key] = frozenset(row[key])
        return Frame(pid=pid, **row)

    def sample(self) -> Frame | None:
        return self._read()

    def restart(self, expected: Frame) -> None:
        if self.sample() != expected or not (expected.draft_empty and expected.idle and expected.editable):
            raise ValueError("host changed before restart")
        self.relaunch(expected.pid)

    def select(self, expected: Frame, thread: str) -> None:
        if self._read(expected, thread) != expected:
            raise ValueError("host changed before switch")
