"""Black-box export and package checks. Only temporary synthetic inputs."""

import base64
import csv
import hashlib
import io
import runpy
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/release_check.py"
PREFIX = "agenthub_memory-1.0.0"
MODULE = "agenthub_memory/__init__.py"
METADATA = (
    b"Metadata-Version: 2.4\nName: agenthub-memory\nVersion: 1.0.0\n"
    b"License-Expression: LicenseRef-MITNC-1.1\nLicense-File: LICENSE\n\n"
)
HOLDOUT = "tests/fixtures/retrieval_holdout.json"
REPO_ONLY = (".gitignore", ".github/workflows/check.yml")
PUBLIC = (
    "README.md",
    "LICENSE",
    "scripts/release_check.py",
    "docs/index.html",
    "docs/guide.md",
)
GROUNDING = "tests/fixtures/grounding_holdout.json"
MEMORY = (*PUBLIC, MODULE, "run.py", "tests/test_example.py", HOLDOUT, GROUNDING)


def run(root, *args, ok=True):
    result = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args, "--root", str(root)],
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=15,
    )
    assert result.returncode == (0 if ok else 1), result.stderr
    return result


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "source"
    for path in (*MEMORY, *REPO_ONLY):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(b"fixture")
    (root / "LICENSE").write_bytes((Path(__file__).resolve().parents[1] / "LICENSE").read_bytes())
    (root / "pyproject.toml").write_text(
        '[project]\nname="agenthub-memory"\nversion="1.0.0"\nlicense="LicenseRef-MITNC-1.1"\nlicense-files=["LICENSE"]\n'
    )
    (root / "MANIFEST.in").write_text("prune tests\ninclude " + " ".join(MEMORY))
    (root / MODULE).write_bytes(b'__version__ = "1.0.0"\n')
    return root


def test_pruning_an_explicit_test_is_a_staging_error(repo, tmp_path):
    with (repo / "MANIFEST.in").open("a") as out:
        out.write("\nprune tests\n")
    result = run(repo, "stage", "--out", tmp_path / "clean", ok=False)
    assert "prune tests before" in result.stderr


def test_export_only_reviewed_files(repo, tmp_path):
    (repo / "archive").mkdir()
    (repo / "archive" / "before.sqlite").write_bytes(b"private")
    (repo / "docs" / "personal.md").write_text("local inventory")
    dest = tmp_path / "clean"
    run(repo, "stage", "--out", dest)
    assert {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()} == {
        "MANIFEST.in",
        "pyproject.toml",
        *MEMORY,
        *REPO_ONLY,
    }
    run(repo, "stage", "--out", dest, ok=False)
    (repo / "agenthub_memory" / "unlisted.py").write_text("not reviewed")
    run(repo, "stage", "--out", tmp_path / "new", ok=False)


@pytest.mark.parametrize(
    "extra",
    [
        "archive/foo.py",
        "docs/.env",
        "docs/../README.md",
        "docs/*.md",
        "docs/report.sqlite",
        "tests/fixtures/private.json",
        "docs/other.html",
        "scripts/private.py",
        "agenthub_memory/web/data.json",
    ],
)
def test_no_globs_private_or_traversal(repo, tmp_path, extra):
    if ".." not in extra and "*" not in extra:
        (repo / extra).parent.mkdir(parents=True, exist_ok=True)
        (repo / extra).write_text("local inventory")
    with (repo / "MANIFEST.in").open("a") as out:
        out.write("\ninclude " + extra)
    run(repo, "stage", "--out", tmp_path / "public", ok=False)


def test_holdout_only_allowed_for_memory(repo, tmp_path):
    project = repo / "pyproject.toml"
    project.write_text(project.read_text().replace("agenthub-memory", "agent-plugin-check"))
    module = "src/apcheck/version.py"
    (repo / module).parent.mkdir(parents=True)
    (repo / module).write_bytes(b'VERSION = "1.0.0"')
    (repo / "CONTRIBUTING.md").write_text("Help")
    manifest = repo / "MANIFEST.in"
    manifest.write_text("include " + " ".join((*PUBLIC, module, "CONTRIBUTING.md")))
    run(repo, "stage", "--out", tmp_path / "valid")
    with manifest.open("a") as out:
        out.write("\ninclude " + HOLDOUT)
    run(repo, "stage", "--out", tmp_path / "invalid", ok=False)


@pytest.mark.parametrize("required", ["README.md", "LICENSE", "docs/index.html", HOLDOUT, GROUNDING])
def test_required_in_manifest(repo, tmp_path, required):
    manifest = repo / "MANIFEST.in"
    manifest.write_text(manifest.read_text().replace(required, ""))
    run(repo, "stage", "--out", tmp_path / "invalid", ok=False)


def test_secret_is_not_logged(repo, tmp_path):
    marker = "ghp_" + "Z" * 36
    (repo / MODULE).write_text(marker)
    result = run(repo, "stage", "--out", tmp_path / "public", ok=False)
    assert marker not in result.stdout + result.stderr


def packages(repo, dist, issue):
    dist.mkdir()
    with tarfile.open(dist / (PREFIX + ".tar.gz"), "w:gz") as archive:
        members = {n: (repo / n).read_bytes() for n in ("MANIFEST.in", *MEMORY, "pyproject.toml")}
        members["PKG-INFO"] = METADATA
        if issue == "archive":
            members["archive/database.db"] = b"private"
        if issue == "source":
            members[MODULE] = b"stale"
        for name, body in members.items():
            entry = tarfile.TarInfo(f"{PREFIX}/{name}")
            entry.size = len(body)
            archive.addfile(entry, io.BytesIO(body))
    info = PREFIX + ".dist-info/"
    with zipfile.ZipFile(dist / (PREFIX + "-py3-none-any.whl"), "w") as archive:
        contents = {
            MODULE: (repo / MODULE).read_bytes(),
            info + "WHEEL": b"Wheel-Version: 1.0",
            info + "top_level.txt": b"agenthub_memory",
            info + "METADATA": METADATA,
            info + "licenses/LICENSE": (repo / "LICENSE").read_bytes(),
        }
        if issue == "license":
            contents[info + "licenses/LICENSE"] = b"unreviewed license"
        if issue == "no-license":
            del contents[info + "licenses/LICENSE"]
        if issue == "license-metadata":
            contents[info + "METADATA"] = METADATA.replace(b"LicenseRef-MITNC-1.1", b"MIT")
        if issue == "extra":
            contents["agenthub_memory/local.py"] = b"unexpected"
        if issue == "wrong-version":
            contents[info + "METADATA"] = METADATA.replace(b"1.0.0", b"2.0.0")
        if issue == "changed":
            contents[MODULE] = b"changed"
        rows = io.StringIO()
        out = csv.writer(rows)
        for name, body in contents.items():
            digest = base64.urlsafe_b64encode(hashlib.sha256(body).digest()).decode().rstrip("=")
            out.writerow([name, "sha256=" + digest, 0 if issue == "record" else len(body)])
            archive.writestr(name, body)
        out.writerow([info + "RECORD", "", ""])
        archive.writestr(info + "RECORD", rows.getvalue())


@pytest.mark.parametrize(
    "issue",
    [
        "",
        "extra",
        "record",
        "changed",
        "wrong-version",
        "archive",
        "source",
        "license",
        "no-license",
        "license-metadata",
    ],
)
def test_verify_exact_artifacts(repo, tmp_path, issue):
    dist = tmp_path / "dist"
    packages(repo, dist, issue)
    result = run(repo, "verify", "--dist", dist, ok=not issue)
    if not issue:
        assert result.stdout.splitlines() == [
            f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}"
            for path in [dist / (PREFIX + ".tar.gz"), dist / (PREFIX + "-py3-none-any.whl")]
        ]


@pytest.mark.parametrize("tag", ["v1.0.0", "v1.0.1", "1.0.0", "v1.0.0-dev", "v1.0.0\n", ""])
def test_tag_must_match_exactly(repo, tmp_path, tag):
    dist = tmp_path / "dist"
    packages(repo, dist, "")
    valid = tag == "v1.0.0"
    result = run(repo, "verify", "--tag", tag, "--dist", dist, ok=valid)
    if not valid:
        assert not result.stdout
        assert "tag" in result.stderr


def test_checksums_identify_only_the_verified_archives(repo, tmp_path, monkeypatch, capsys):
    dist = tmp_path / "dist"
    packages(repo, dist, "")
    files = list(dist.iterdir())
    expected = {f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for p in files}
    original = zipfile.ZipFile

    class ChangedAfterRead(original):
        def __exit__(self, *args):
            super().__exit__(*args)
            for path in files:
                path.write_bytes(b"replaced after verification")

    monkeypatch.setattr(zipfile, "ZipFile", ChangedAfterRead)
    runpy.run_path(str(SCRIPT))["verify"](repo, dist)
    assert all(p.read_bytes() == b"replaced after verification" for p in files)
    assert set(capsys.readouterr().out.splitlines()) == expected


def test_refuse_substituted_license(repo, tmp_path):
    (repo / "LICENSE").write_bytes(b"MIT License")
    run(repo, "stage", "--out", tmp_path / "out", ok=False)
