import io
import tarfile
import zipfile

import pytest

from apcheck import Target, assess


def test_install(tmp_path):
    z = tmp_path / "example.zip"
    with zipfile.ZipFile(z, "w") as bundle:
        bundle.writestr("package/package.json", '{"main":"lib/index.js"}')
        bundle.writestr("package/lib/index.js", 'import "./needed.js"')
    assert assess([Target(z)])["status"] == "fail"
    with zipfile.ZipFile(z, "a") as bundle:
        bundle.writestr("package/lib/needed.js", "export default 5;")
    assert assess([Target(z)])["status"] == "pass"
    t = tmp_path / "demo.tgz"
    with tarfile.open(t, "w:gz") as out:
        f = tarfile.TarInfo("package/package.json")
        f.size = 2
        out.addfile(f, io.BytesIO(b"{}"))
    assert assess([Target(t)])["summary"]["files"] == 1


@pytest.mark.parametrize("bad", ["../outside.py", "/outside.py", "CON", "a/../outside.py", "d:odd.py"])
def test_bad_entry(tmp_path, bad):
    z = tmp_path / "test.zip"
    with zipfile.ZipFile(z, "w") as out:
        out.writestr(bad, "invalid")
    with pytest.raises(ValueError):
        assess([Target(z)])
