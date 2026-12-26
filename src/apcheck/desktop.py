"""Launch a local desktop console in the default browser."""

from __future__ import annotations

import argparse
import json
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
                self.send(json.dumps(result, allow_nan=False).encode(), "application/json")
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


if __name__ == "__main__":
    main()
