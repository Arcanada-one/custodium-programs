#!/usr/bin/env python3
"""Validate every program package in this repository. Source-only: nothing is executed or imported.

Checks per package (programs/<domain>/<family>/revisions/<revision>/manifest.json):
  1. the record matches schemas/library-package/v1.schema.json;
  2. program_id and revision match the directory names;
  3. the source closure lists exactly the package's regular files except the root manifest.json, once each, with no
     symbolic links anywhere in the package, and each byte digest and size match;
  0. the record, both schemas and the fixture cases are strict UTF-8 JSON: no duplicate member name (also after
     unescaping), no NaN/Infinity and no number that overflows to a non-finite float (C77, same as the importer);
  4. the entrypoint and both schemas are in the closure, and both schemas pass tools/schema_policy.py: JSON Schema
     2020-12 only (also in every subschema and reference target), every $ref/$dynamicRef resolving inside the schema
     file itself, nothing fetched from a file or the network; the input is an object with additionalProperties=false;
  5. the entrypoint defines step() and uses none of the forbidden constructs (network, modules, eval, timers,
     ambient clock or randomness);
  6. synthetic fixture cases in fixtures/<family>/<revision>/cases.json are accepted or rejected by the input schema
     as declared.
Usage: python3 tools/validate.py [repository root]. Exit status 0 only when every package passes.
"""
import hashlib
import json
import re
import sys
from pathlib import Path

import jsonschema

sys.path.insert(0, str(Path(__file__).resolve().parent))
from schema_policy import closed_validator, schema_problem, strict_loads  # noqa: E402

FORBIDDEN = [
    (r"\brequire\s*\(", "module loading"), (r"\bimport\b", "module loading"), (r"\beval\s*\(", "eval"),
    (r"\bFunction\s*\(", "dynamic code"), (r"\bfetch\s*\(", "network"), (r"XMLHttpRequest|WebSocket", "network"),
    (r"\bprocess\b|\bglobalThis\b|\bDeno\b|\bBun\b", "host access"), (r"\bsetTimeout|\bsetInterval", "timers"),
    (r"\bDate\s*\.\s*now|\bnew\s+Date\b|\bMath\s*\.\s*random", "ambient clock or randomness"),
]


def check_package(root: Path, manifest_path: Path, package_schema: dict) -> list[str]:
    errs = []
    pkg = manifest_path.parent
    try:
        m = strict_loads(manifest_path.read_bytes())
    except (ValueError, RecursionError) as e:
        return [f"{manifest_path}: not strict JSON ({e})"]
    for e in jsonschema.Draft202012Validator(package_schema).iter_errors(m):
        errs.append(f"{manifest_path}: {'/'.join(map(str, e.path)) or '<root>'}: {e.message}")
    if errs:
        return errs
    family, revision = pkg.parent.parent.name, pkg.name
    if m["program_id"] != family or m["revision"] != revision:
        errs.append(f"{manifest_path}: program_id/revision {m['program_id']}/{m['revision']} != directory {family}/{revision}")
    paths = [c["path"] for c in m["source_closure"]]
    for dup in sorted({x for x in paths if paths.count(x) > 1}):
        errs.append(f"{pkg}: closure lists {dup} more than once")
    if errs:
        return errs
    listed = {c["path"]: c for c in m["source_closure"]}
    on_disk = set()
    for p in pkg.rglob("*"):
        rel = p.relative_to(pkg).as_posix()
        if p.is_symlink():
            errs.append(f"{pkg}: {rel} is a symbolic link; only regular files are allowed")
        elif p.is_file() and rel != "manifest.json":
            on_disk.add(rel)
    if errs:
        return errs
    for extra in sorted(on_disk - listed.keys()):
        errs.append(f"{pkg}: file {extra} is not in the source closure")
    for missing in sorted(listed.keys() - on_disk):
        errs.append(f"{pkg}: closure names {missing}, which does not exist")
    for path, c in listed.items():
        f = pkg / path
        if path in on_disk:
            raw = f.read_bytes()
            if hashlib.sha256(raw).hexdigest() != c["sha256"] or len(raw) != c["bytes"]:
                errs.append(f"{pkg}: {path} does not match its digest or size")
    for key in ("entrypoint", "input_schema", "output_schema"):
        if m[key] not in listed:
            errs.append(f"{pkg}: {key} {m[key]} is not in the source closure")
    if errs:
        return errs
    schemas = {}
    for key in ("input_schema", "output_schema"):
        try:
            s = strict_loads((pkg / m[key]).read_bytes())
        except (ValueError, RecursionError) as e:
            errs.append(f"{pkg}: {m[key]} is not strict JSON ({str(e).splitlines()[0]})")
            continue
        problem = schema_problem(s)
        if problem is not None:
            errs.append(f"{pkg}: {m[key]} {problem}")
        else:
            schemas[key] = s
    # A boolean schema (true/false) is valid JSON Schema and passes the shared policy, but it is not a closed
    # object: test the shape before reading members from it (Talomnia-Brain C363).
    if "input_schema" in schemas and (not isinstance(schemas["input_schema"], dict)
                                      or schemas["input_schema"].get("type") != "object"
                                      or schemas["input_schema"].get("additionalProperties") is not False):
        errs.append(f"{pkg}: the input schema must be an object with additionalProperties=false")
    src = (pkg / m["entrypoint"]).read_text()
    code = re.sub(r"//[^\n]*|/\*.*?\*/", "", src, flags=re.S)
    if not re.search(r"\bfunction\s+step\s*\(", code):
        errs.append(f"{pkg}: {m['entrypoint']} does not define function step(input, state)")
    for rx, what in FORBIDDEN:
        if re.search(rx, code):
            errs.append(f"{pkg}: {m['entrypoint']} uses a forbidden construct ({what})")
    cases = root / "fixtures" / family / revision / "cases.json"
    if not cases.is_file():
        errs.append(f"{pkg}: no synthetic cases at {cases.relative_to(root)}")
    elif "input_schema" in schemas:
        try:
            c = strict_loads(cases.read_bytes())
        except (ValueError, RecursionError) as e:
            return errs + [f"{cases}: not strict JSON ({e})"]
        v = closed_validator(schemas["input_schema"])
        if not c.get("valid") or not c.get("invalid"):
            errs.append(f"{cases}: needs at least one valid and one invalid case")
        for case in c.get("valid", []):
            if not v.is_valid(case["input"]):
                errs.append(f"{cases}: valid case {case['name']!r} is rejected by the input schema")
        for case in c.get("invalid", []):
            if v.is_valid(case["input"]):
                errs.append(f"{cases}: invalid case {case['name']!r} is accepted by the input schema")
    return errs


def main(root: Path) -> int:
    package_schema = json.loads((root / "schemas/library-package/v1.schema.json").read_text())
    jsonschema.Draft202012Validator.check_schema(package_schema)
    jsonschema.Draft202012Validator.check_schema(json.loads((root / "schemas/lifecycle-event/v1.schema.json").read_text()))
    manifests = sorted((root / "programs").glob("*/*/revisions/*/manifest.json"))
    errs = [] if manifests else ["no packages found under programs/"]
    for mp in manifests:
        errs += check_package(root, mp, package_schema)
    for e in errs:
        print("FAIL", e)
    print(f"{len(manifests)} package(s), {len(errs)} problem(s)")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent)))
