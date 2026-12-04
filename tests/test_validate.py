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


# ---------------------------------------------------------------- LIB-02 C69/C205: one schema policy
VECTORS = json.loads((Path(__file__).parent / "schema_vectors.json").read_text())["vectors"]
REFUSE = [v for v in VECTORS if v["verdict"] == "refuse"]


@pytest.fixture
def no_retrieval(monkeypatch):
    import urllib.request
    calls = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: calls.append(a) or 1 / 0)
    yield calls
    assert calls == []


@pytest.mark.parametrize("v", VECTORS, ids=[v["name"] for v in VECTORS])
def test_schema_policy_vectors(v, no_retrieval):
    import schema_policy
    problem = schema_policy.schema_problem(v["schema"])
    assert (problem is None) == (v["verdict"] == "admit"), problem
    if problem is None:
        val = schema_policy.closed_validator(v["schema"])
        assert all(val.is_valid(x) for x in v["valid"]) and not any(val.is_valid(x) for x in v["invalid"])


def _embed(repo, name, fn):
    """Change one packaged schema in place and re-pin its digest, so only the schema policy can fail."""
    f = repo / PKG / name
    s = json.loads(f.read_text())
    fn(s)
    f.write_text(json.dumps(s))
    raw = f.read_bytes()
    edit_manifest(repo, lambda m: [c.update(sha256=_digest(raw), bytes=len(raw))
                                   for c in m["source_closure"] if c["path"] == name])


@pytest.mark.parametrize("name", ["input.schema.json", "output.schema.json"])
@pytest.mark.parametrize("v", REFUSE, ids=[v["name"] for v in REFUSE])
def test_a_packaged_schema_outside_the_policy_is_refused(repo, capsys, no_retrieval, name, v):
    def put(s):
        s.setdefault("$defs", {})["probe"] = v["schema"]
        s["properties"] = {**s.get("properties", {}), "probe": {"$ref": "#/$defs/probe"}}
    _embed(repo, name, put)
    assert validate.main(repo) == 1
    out = capsys.readouterr().out
    assert f"{name} " in out and ("does not resolve inside the schema" in out or "dialect" in out
                                  or "not a valid JSON Schema 2020-12" in out)


def test_a_supported_local_reference_is_admitted(repo, no_retrieval):
    _embed(repo, "output.schema.json", lambda s: (s.setdefault("$defs", {}).update(n={"type": "integer"}),
                                                  s.setdefault("properties", {}).update(probe={"$ref": "#/$defs/n"})))
    assert validate.main(repo) == 0


# ---------------------------------------------------------------- LIB-02 C77: strict JSON, same as the importer
def _raw_member(repo, name, raw):
    """Write raw bytes for one closure member and re-pin its digest and size, so only strict parsing can fail."""
    (repo / PKG / name).write_bytes(raw)
    edit_manifest(repo, lambda m: [c.update(sha256=_digest(raw), bytes=len(raw))
                                   for c in m["source_closure"] if c["path"] == name])


def test_a_duplicate_record_member_is_refused(repo, capsys):
    p = repo / PKG / "manifest.json"
    text = json.dumps(json.loads(p.read_text()), indent=2)
    p.write_text(text.replace('"max_risk_class": "read"', '"max_risk_class": "write_reversible", "max_risk_class": "read"', 1))
    assert validate.main(repo) == 1
    assert "not strict JSON (duplicate member 'max_risk_class')" in capsys.readouterr().out


@pytest.mark.parametrize("name, mutate, reason", [
    ("input.schema.json", lambda t: t.replace('"additionalProperties": false', '"additionalProperties": false, "additionalProperties": true', 1),
     "duplicate member 'additionalProperties'"),
    ("output.schema.json", lambda t: t.rstrip()[:-1] + ', "properties": {"a": {}, "\\u0061": {}}}', "duplicate member 'a'"),
    ("input.schema.json", lambda t: t.replace('"additionalProperties": false', '"additionalProperties": false, "maxProperties": NaN', 1),
     "non-JSON constant NaN"),
    ("input.schema.json", lambda t: t.replace('"additionalProperties": false', '"additionalProperties": false, "maxProperties": Infinity', 1),
     "non-JSON constant Infinity"),
    ("input.schema.json", lambda t: t.replace('"additionalProperties": false', '"additionalProperties": false, "maxProperties": 1e999', 1),
     "non-finite number 1e999"),
])
def test_a_schema_outside_strict_json_is_refused(repo, capsys, name, mutate, reason):
    text = (repo / PKG / name).read_text()
    changed = mutate(text)
    assert changed != text
    _raw_member(repo, name, changed.encode())
    assert validate.main(repo) == 1
    assert f"{name} is not strict JSON ({reason})" in capsys.readouterr().out


def test_a_record_in_another_unicode_encoding_is_refused(repo, capsys):
    p = repo / PKG / "manifest.json"
    p.write_bytes(p.read_text().encode("utf-16"))
    assert validate.main(repo) == 1
    assert "not strict JSON" in capsys.readouterr().out


def test_strict_json_control_reformatted_schema_still_passes(repo):
    name = "input.schema.json"
    _raw_member(repo, name, json.dumps(json.loads((repo / PKG / name).read_text()), indent=4).encode())
    assert validate.main(repo) == 0


# ---------------------------------------------------------------- LIB-02 C363: a boolean input schema
@pytest.mark.parametrize("raw", [b"true\n", b"false\n"])
def test_a_boolean_input_schema_gets_the_closed_object_diagnostic(repo, capsys, no_retrieval, raw):
    """true and false are valid JSON Schemas that pass the shared policy; they must reach the normal input-schema
    diagnostic (exit 1), not an AttributeError. The output schema has no such rule and is not touched."""
    _raw_member(repo, "input.schema.json", raw)
    assert validate.main(repo) == 1
    out = capsys.readouterr().out
    assert "the input schema must be an object with additionalProperties=false" in out
