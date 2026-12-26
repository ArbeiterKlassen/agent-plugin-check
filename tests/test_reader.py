import json

import pytest

from apcheck import Target, assess
from apcheck.reader import handle


def test_reader(tmp_path):
    d = assess([Target(tmp_path)])

    def call(**kw):
        r = handle(d, dict(method="tools/call", id=1, params=dict(name="quality_report", arguments=kw)))
        return json.loads(r["result"]["content"][0]["text"])

    assert call()["status"] == "fail"
    assert call(section="findings", blockers=True)["items"][0]["rule"] == "SCOPE.EMPTY"
    assert call(section="inventory", offset=8)["items"] == []
    assert handle(d, {"method": "tools/list", "id": 1})["result"]["tools"][0]["name"] == "quality_report"
    assert handle(d, {"method": "initialize", "id": 1})["result"]["protocolVersion"]
    assert handle(d, {"method": "notifications/initialized"}) is None
    assert handle(d, {"method": "ping", "id": 1})["result"] == {}
    assert handle(d, {"method": "foo", "id": 1})["error"]["code"] == -32601
    with pytest.raises(ValueError):
        call(section="secrets")
    with pytest.raises(ValueError):
        call(limit=21)
    with pytest.raises(ValueError):
        call(path="other")
