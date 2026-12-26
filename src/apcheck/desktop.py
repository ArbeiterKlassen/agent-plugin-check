"""Launch a local desktop console in the default browser."""

from __future__ import annotations

import argparse
import json
import locale
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path

from .catalog import Catalog, read_catalog

ASSETS = {
    "/": ("desktop.html", "text/html"),
    "/desktop.css": ("desktop.css", "text/css"),
    "/desktop.js": ("desktop.js", "text/javascript"),
    "/insights.js": ("insights.js", "text/javascript"),
}


def serve(config: Catalog, port: int = 0):
    token = secrets.token_urlsafe(32)
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def send(self, body: bytes, mime: str, code=200):
            self.send_response(code)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            )
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") != host or self.path not in ASSETS:
                return self.send(b"", "text/plain", 404)
            name, mime = ASSETS[self.path]
            self.send(files("apcheck").joinpath(name).read_bytes(), mime)

        def do_POST(self):
            authorization = self.headers.get("Authorization", "")
            if (
                self.path not in ("/catalog", "/scan")
                or self.headers.get("Host") != host
                or self.headers.get("Origin") != origin
                or not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode())
            ):
                return self.send(b"", "text/plain", 403)
            if not lock.acquire(False):
                return self.send(b"", "text/plain", 409)
            try:
                result = read_catalog(config, scan=self.path == "/scan")
                # Keep non-ASCII findings compact. Preserve escaped lone surrogates
                # without turning one unusual file name into a catalog-wide failure.
                data = json.dumps(result, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
                self.send(data.encode("utf-8", "backslashreplace"), "application/json")
            except ConnectionError:
                # A closed tab may have stopped reading a large history response.
                return
            except Exception:
                self.send(b"", "text/plain", 500)
            finally:
                lock.release()

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    host = f"127.0.0.1:{server.server_port}"
    origin = f"http://{host}"
    return server, f"{origin}/#{token}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports", type=Path, action="append", default=[])
    parser.add_argument("--plugin", type=Path, action="append", default=[])
    parser.add_argument("--config", type=Path)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args(argv)
    try:
        config = Catalog.load(args.config, args.reports, args.plugin)
        server, url = serve(config, args.port)
    except (ValueError, OSError, OverflowError) as exc:
        parser.error(str(exc))
    with server:
        if args.no_open or not webbrowser.open(url):
            print(url, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


class LocalSession:
    """Own only the workbench server. Closing this session never touches a plugin."""

    def __init__(self) -> None:
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.url = ""

    def start(self, config: Catalog) -> None:
        if self.server:
            raise RuntimeError("session already started")
        server, url = serve(config)
        worker = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        try:
            worker.start()
        except RuntimeError:
            server.server_close()
            raise
        self.server, self.thread, self.url = server, worker, url

    def close(self) -> None:
        if self.server and self.thread:
            self.server.shutdown()
            self.thread.join()
            self.server.server_close()
            self.server, self.thread, self.url = None, None, ""


def launch() -> None:
    """Graphical entry point for a reports folder or an explicit catalog file."""
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except ImportError as exc:
        raise SystemExit("Tk required. Alternatively use apcheck-desktop --reports DIR.") from exc

    session = LocalSession()
    root = tk.Tk()
    root.title("Agent Plugin Check")
    root.resizable(False, False)
    window = ttk.Frame(root, padding=24)
    window.grid()
    chinese = (locale.getlocale()[0] or "").lower().startswith(("zh", "chinese"))

    def label(zh: str, en: str) -> str:
        return zh if chinese else en

    def reopen() -> None:
        if not webbrowser.open(session.url):
            messagebox.showwarning(
                root.title(),
                label("无法打开浏览器，请检查默认浏览器设置。", "Check your default browser settings."),
            )

    def stop() -> None:
        session.close()
        for button in (folder, config):
            button.configure(state="normal")
        for button in (browser, end):
            button.configure(state="disabled")
        status.set(label("选择本机报告目录或配置文件。", "Choose a local reports folder or configuration."))

    def choose(use_config: bool) -> None:
        selection = (
            filedialog.askopenfilename(parent=root, filetypes=[("TOML", "*.toml")])
            if use_config
            else filedialog.askdirectory(parent=root, mustexist=True)
        )
        if not selection:
            return
        path = Path(selection)
        try:
            session.start(Catalog.load(path) if use_config else Catalog.load(None, [path]))
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror(root.title(), str(exc))
            return
        status.set(label("正在运行 · ", "Running · ") + path.name)
        for button in (folder, config):
            button.configure(state="disabled")
        for button in (browser, end):
            button.configure(state="normal")
        reopen()

    status = tk.StringVar()
    ttk.Label(window, textvariable=status, wraplength=360).grid(row=0, columnspan=2, sticky="w", pady=8)
    folder = ttk.Button(window, text=label("报告目录", "Reports folder"), command=lambda: choose(False))
    config = ttk.Button(window, text=label("配置文件", "Catalog file"), command=lambda: choose(True))
    browser = ttk.Button(window, text=label("重新打开", "Reopen browser"), command=reopen)
    end = ttk.Button(window, text=label("停止工作台", "Stop workbench"), command=stop)
    for i, button in enumerate((folder, config, browser, end)):
        button.grid(row=1 + i // 2, column=i % 2, sticky="ew", padx=3, pady=4)
    stop()
    try:
        root.mainloop()
    finally:
        session.close()


if __name__ == "__main__":
    main()
