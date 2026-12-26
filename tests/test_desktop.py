import json
import threading
from http.client import HTTPConnection

import pytest

from apcheck.catalog import Catalog, read_catalog, summary
from apcheck.desktop import main, serve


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
        for path in ("/", "/desktop.css", "/desktop.js"):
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
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_empty():
    with pytest.raises(SystemExit):
        main([])
