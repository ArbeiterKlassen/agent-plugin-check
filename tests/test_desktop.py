import json
import os
import threading
from http.client import HTTPConnection
from types import SimpleNamespace

import pytest

from apcheck import catalog
from apcheck.catalog import Catalog, read_catalog, summary
from apcheck.desktop import LocalSession, main, serve


def report():
    return dict(
        schema=1,
        status="pass",
        inventory=[dict(name="demo", version="2")],
        summary=dict(targets=1),
        findings=[dict(message="<script>")],
        probes=[dict(passed=True)],
    )


def test_load_and_scan(tmp_path):
    config = tmp_path / "c.toml"
    folder = tmp_path / "plug"
    folder.mkdir()
    (folder / "main.py").write_text("raise RuntimeError('never run')")
    config.write_text('reports=["."]\nplugins=["plug"]\nmax_reports=1')
    (tmp_path / "report.json").write_text(json.dumps(report()))
    catalog = Catalog.load(config, [tmp_path])
    result = read_catalog(catalog)
    assert len(result["items"]) == 1
    assert result["items"][0]["probes"][0]["status"] == "pass"
    assert result["items"][0]["inventory"][0]["version"] == "2"
    assert read_catalog(catalog, scan=True)["items"][0]["inventory"][0]["files"] == "1"
    assert read_catalog(Catalog((tmp_path,), max_bytes=1))["warnings"]
    assert read_catalog(Catalog((tmp_path,), max_entries=1))["warnings"]
    (folder / "soak.json").write_text("{}")
    assert read_catalog(catalog)["warnings"]


@pytest.mark.parametrize(
    "body",
    [
        "unknown=2",
        "plugins=1",
        "reports=[1]",
        "reports=[]",
        'reports=["c.toml"]',
        'reports=["."]\ndepth=true',
    ],
)
def test_bad_options(tmp_path, body):
    config = tmp_path / "c.toml"
    config.write_text(body)
    with pytest.raises(ValueError):
        Catalog.load(config)


@pytest.mark.parametrize(
    "data",
    [[], {}, dict(summary={}, schema=5), dict(report(), status=None), dict(report(), findings=[None])],
)
def test_bad_report(data):
    with pytest.raises(ValueError):
        summary(data, "demo", "", 4)


def test_history(tmp_path):
    for name in ("soak", "benchmark"):
        data = dict(
            schema=f"apcheck.{name}/1", status="pass", summary={}, runs=[{}, {}], comparisons=[{}, {}]
        )
        (tmp_path / f"{name}.json").write_text(json.dumps(data))
    (tmp_path / "report.json").write_text("broken")
    results = read_catalog(Catalog((tmp_path,), detail_limit=1))
    assert {r["kind"] for r in results["items"]} == {"soak", "benchmark"}
    assert all(r["truncated"] for r in results["items"])
    assert len(results["warnings"]) == 1


def test_server(tmp_path):
    server, url = serve(Catalog((tmp_path,)))
    origin, token = url.split("/#")
    thread = threading.Thread(target=server.serve_forever)
    thread.start()

    def request(path, method="GET", **headers):
        with_connection = HTTPConnection(*server.server_address, timeout=4)
        try:
            with_connection.request(method, path, headers=headers)
            response = with_connection.getresponse()
            return response.status, response.read()
        finally:
            with_connection.close()

    try:
        for path in ("/", "/desktop.css", "/desktop.js", "/insights.js"):
            code, body = request(path)
            assert code == 200 and token.encode() not in body
        assert request("/../report.json")[0] == 404
        assert request("/", Host="example.org")[0] == 404
        auth = {"Authorization": "Bearer " + token, "Origin": origin}
        for path in ("/catalog", "/scan"):
            assert request(path, "POST")[0] == 403
            assert request(path, "POST", **dict(auth, Origin="null"))[0] == 403
            assert request(path, "POST", **dict(auth, Authorization="Bearer invalid"))[0] == 403
            assert json.loads(request(path, "POST", **auth)[1])["items"] == []
        # A non-ASCII label and a surrogate from a legacy file name can coexist.
        original = "诊断记录\udcfe"
        data = dict(report(), findings=[dict(message=original)])
        (tmp_path / "report.json").write_text(json.dumps(data), encoding="utf-8")
        status, body = request("/catalog", "POST", **auth)
        assert status == 200 and "诊断记录".encode() in body
        assert json.loads(body)["items"][0]["findings"][0]["message"] == original
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_empty():
    with pytest.raises(SystemExit):
        main([])


def test_gui_session_reopens_on_fresh_token(tmp_path):
    session = LocalSession()
    session.close()
    urls = []
    for _ in range(2):
        try:
            session.start(Catalog((tmp_path,)))
            urls.append(session.url)
            assert session.server and session.thread and session.thread.is_alive()
            with pytest.raises(RuntimeError):
                session.start(Catalog((tmp_path,)))
            conn = HTTPConnection(*session.server.server_address, timeout=4)
            try:
                conn.request("GET", "/")
                assert conn.getresponse().status == 200
            finally:
                conn.close()
        finally:
            session.close()
        assert not session.url and not session.thread and not session.server
    assert urls[0].split("#")[1] != urls[1].split("#")[1]


def test_reject_linked_reports(tmp_path):
    file = tmp_path / "report.json"
    file.write_text(json.dumps(report()))
    try:
        (tmp_path / "second-copy").hardlink_to(file)
    except OSError:
        pytest.skip("hard links unavailable")
    assert read_catalog(Catalog((tmp_path,)))["items"] == []


@pytest.mark.parametrize("event", ["replace", "retime"])
def test_changed_during_open_or_read_never_forms_a_history_point(tmp_path, monkeypatch, event):
    source = tmp_path / "report.json"
    source.write_text(json.dumps(report()))
    other = tmp_path / "other.bin"
    other.write_text("changed")
    calls = 0

    def changed(fd):
        nonlocal calls
        calls += 1
        if event == "replace":
            return other.stat()
        info = os.fstat(fd)
        if calls == 1:
            return info
        return SimpleNamespace(st_size=info.st_size, st_mtime_ns=info.st_mtime_ns + 1)

    # Stub only the reader to avoid mutating another test's file descriptors.
    monkeypatch.setattr(catalog, "os", SimpleNamespace(scandir=os.scandir, path=os.path, fstat=changed))
    result = read_catalog(Catalog((tmp_path,)))
    assert not result["items"] and len(result["warnings"]) == 1
    assert str(tmp_path) not in result["warnings"][0]


def test_missing_roots_do_not_leak_their_ancestors(tmp_path):
    missing = tmp_path / "missing"
    result = read_catalog(Catalog((missing,), plugins=(missing,)), scan=True)
    assert not result["items"] and len(result["warnings"]) == 2
    assert str(tmp_path) not in json.dumps(result, ensure_ascii=False)


def test_read_budget_is_inclusive(tmp_path):
    source = tmp_path / "report.json"
    payload = json.dumps(report()).encode()
    source.write_bytes(payload)
    assert len(read_catalog(Catalog((tmp_path,), max_bytes=len(payload)))["items"]) == 1
    blocked = read_catalog(Catalog((tmp_path,), max_bytes=len(payload) - 1))
    assert not blocked["items"] and len(blocked["warnings"]) == 1


def test_scan_never_persists(tmp_path):
    folder = tmp_path / "demo"
    folder.mkdir()
    (folder / "package.json").write_text('{"name":"demo","version":"1.0.0"}')
    catalog = Catalog.load(None, [tmp_path], [folder])
    assert read_catalog(catalog, scan=True)["items"][0]["live"] is True
    assert read_catalog(catalog)["items"] == []
    assert not (tmp_path / "report.json").exists()
