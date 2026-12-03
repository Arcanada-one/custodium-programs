"""Each test copies the repository to a temporary directory, breaks one thing and expects validate.py to refuse."""
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import validate  # noqa: E402

PKG = Path("programs/items/items.titles/revisions/1")


@pytest.fixture
def repo(tmp_path):
    for d in ("schemas", "programs", "fixtures"):
        shutil.copytree(ROOT / d, tmp_path / d)
    return tmp_path


def edit_manifest(repo, fn):
    p = repo / PKG / "manifest.json"
    m = json.loads(p.read_text())
    fn(m)
    p.write_text(json.dumps(m))


def test_the_repository_passes():
    assert validate.main(ROOT) == 0


def test_a_changed_source_byte_is_refused(repo):
    f = repo / PKG / "program.js"
    f.write_text(f.read_text().replace("upstream repeated a cursor", "upstream repeated a cursor!"))
    assert validate.main(repo) == 1


def test_a_file_outside_the_closure_is_refused(repo):
    (repo / PKG / "extra.js").write_text("function step(){}\n")
    assert validate.main(repo) == 1


def test_an_unknown_manifest_field_is_refused(repo):
    edit_manifest(repo, lambda m: m.update(grants=["*"]))
    assert validate.main(repo) == 1


def test_a_revision_that_does_not_match_its_directory_is_refused(repo):
    edit_manifest(repo, lambda m: m.update(revision="2"))
    assert validate.main(repo) == 1


@pytest.mark.parametrize("snippet", ["fetch('https://example.invalid/')", "require('fs')", "eval('1')",
                                     "Math.random()", "Date.now()", "process.env"])
def test_a_forbidden_construct_is_refused(repo, snippet):
    f = repo / PKG / "program.js"
    f.write_text(f.read_text() + f"\nvar leak = {snippet};\n")
    edit_manifest(repo, lambda m: [c.update(sha256=__import__("hashlib").sha256(f.read_bytes()).hexdigest(),
                                            bytes=len(f.read_bytes())) for c in m["source_closure"] if c["path"] == "program.js"])
    assert validate.main(repo) == 1


def test_an_open_input_schema_is_refused(repo):
    """Refused by the schema rule itself: the URL case is removed so the fixture check cannot be what fails."""
    cp = repo / "fixtures/items.titles/1/cases.json"
    c = json.loads(cp.read_text())
    c["invalid"] = [x for x in c["invalid"] if "url" not in x["input"]]
    cp.write_text(json.dumps(c))
    f = repo / PKG / "input.schema.json"
    s = json.loads(f.read_text())
    s["additionalProperties"] = True
    f.write_text(json.dumps(s))
    raw = f.read_bytes()
    edit_manifest(repo, lambda m: [c.update(sha256=__import__("hashlib").sha256(raw).hexdigest(), bytes=len(raw))
                                   for c in m["source_closure"] if c["path"] == "input.schema.json"])
    assert validate.main(repo) == 1


def test_a_fixture_case_marked_invalid_that_the_schema_accepts_is_refused(repo):
    p = repo / "fixtures/items.titles/1/cases.json"
    c = json.loads(p.read_text())
    c["invalid"].append({"name": "actually valid", "input": {"project_id": "x", "state": "open", "limit": 1}})
    p.write_text(json.dumps(c))
    assert validate.main(repo) == 1


def _digest(raw):
    import hashlib
    return hashlib.sha256(raw).hexdigest()


def test_a_repeated_closure_path_is_refused(repo, capsys):
    """An earlier wrong declaration must not disappear behind a later correct one."""
    edit_manifest(repo, lambda m: m["source_closure"].insert(0, dict(m["source_closure"][0], sha256="0" * 64)))
    assert validate.main(repo) == 1
    assert "more than once" in capsys.readouterr().out


def test_an_unlisted_nested_manifest_json_is_refused(repo, capsys):
    (repo / PKG / "notes").mkdir()
    (repo / PKG / "notes" / "manifest.json").write_text("{}\n")
    assert validate.main(repo) == 1
    assert "notes/manifest.json is not in the source closure" in capsys.readouterr().out


def test_a_listed_symlink_is_refused(repo, tmp_path_factory, capsys):
    outside = tmp_path_factory.mktemp("outside") / "synthetic.md"
    outside.write_text("synthetic, not secret\n")
    link = repo / PKG / "notes.md"
    link.symlink_to(outside)
    raw = outside.read_bytes()
    edit_manifest(repo, lambda m: m["source_closure"].append(
        {"path": "notes.md", "sha256": _digest(raw), "media_type": "text/markdown", "bytes": len(raw)}))
    assert validate.main(repo) == 1
    assert "notes.md is a symbolic link" in capsys.readouterr().out
