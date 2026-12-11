"""Behavioral QuickJS and Gateway.execute tests for cubrim.benchmark.get_overall_standings/1."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "programs/cubrim/cubrim.benchmark.get_overall_standings/revisions/1"
CASES = ROOT / "fixtures/cubrim.benchmark.get_overall_standings/1/cases.json"
SCOPE = "cubrim.benchmark.read"
IFACE = "cubrim.benchmark.world_snapshot/1"


def _load() -> tuple[dict, str, dict, dict]:
    manifest = json.loads((PKG / "manifest.json").read_text(encoding="utf-8"))
    source = (PKG / manifest["entrypoint"]).read_text(encoding="utf-8")
    in_schema = json.loads((PKG / manifest["input_schema"]).read_text(encoding="utf-8"))
    out_schema = json.loads((PKG / manifest["output_schema"]).read_text(encoding="utf-8"))
    return manifest, source, in_schema, out_schema


def _upstream() -> dict:
    return copy.deepcopy(json.loads(CASES.read_text(encoding="utf-8"))["upstream_snapshot"])


def _valid(schema: dict, instance: Any) -> None:
    sys.path.insert(0, str(ROOT / "tools"))
    import schema_policy

    errs = list(
        schema_policy.closed_validator(schema).iter_errors(instance)
    )
    assert not errs, [f"{list(e.path)}: {e.message}" for e in errs]


def _run(source: str, program_input: dict, snapshot: Any) -> tuple[Any, list[dict]]:
    """Run step() in QuickJS; returns (result, planned calls). A JS throw raises quickjs.JSException."""
    quickjs = pytest.importorskip("quickjs")
    ctx = quickjs.Context()
    ctx.eval(source)
    calls: list[dict] = []
    state: dict = {"round": 0, "results": [], "memo": None}
    for _ in range(4):
        out = json.loads(ctx.eval(f"JSON.stringify(step({json.dumps(program_input)}, {json.dumps(state)}))"))
        if "result" in out:
            return out["result"], calls
        calls.extend(out["calls"])
        state = {"round": state["round"] + 1, "results": [snapshot for _ in out["calls"]], "memo": out.get("memo")}
    raise AssertionError("step() exceeded max rounds")


def _fails(source: str, snapshot: Any, program_input: dict | None = None) -> None:
    quickjs = pytest.importorskip("quickjs")
    with pytest.raises(quickjs.JSException):
        _run(source, program_input or {}, snapshot)


def test_cases_fixture_matches_input_schema():
    _, _, in_s, _ = _load()
    sys.path.insert(0, str(ROOT / "tools"))
    import schema_policy

    cases = json.loads(CASES.read_text(encoding="utf-8"))
    v = schema_policy.closed_validator(in_s)
    assert all(v.is_valid(c["input"]) for c in cases["valid"])
    assert not any(v.is_valid(c["input"]) for c in cases["invalid"])
    # the fixture mirrors the live document shape: long build marker in code_sha, long cubrim-like settings
    snap = cases["upstream_snapshot"]
    assert "+" in snap["code_sha"] and any(len(s) > 64 for s in snap["archivers"].values())


def test_happy_path_projection_ranking_and_limit():
    _, src, in_s, out_s = _load()
    res, calls = _run(src, {}, _upstream())
    _valid(out_s, res)
    assert calls == [{"interface": IFACE, "project_id": "cubrim", "args": {}}]
    # null-ratio archiver is not ranked; tie between gamma and delta keeps archiver_order
    assert [r["archiver"] for r in res["standings"]] == ["arc-alpha", "arc-gamma", "arc-delta", "arc-epsilon", "arc-beta"]
    assert [r["rank"] for r in res["standings"]] == [1, 2, 3, 4, 5]
    assert res["code_sha"] == "0123456789abcdef0123456789abcdef01234567"
    assert res["generated"] == "2026-01-02" and res["source_task"] == "SYNTH-standings-fixture"
    assert res["complete"] is True
    assert all(set(r) == {"rank", "archiver", "aggregate_ratio"} for r in res["standings"])
    assert "settings" not in json.dumps(res) and "archivers" not in res
    assert len(json.dumps(res, ensure_ascii=False).encode("utf-8")) <= 4096

    limited, _ = _run(src, {"limit": 2}, _upstream())
    _valid(out_s, limited)
    assert [r["archiver"] for r in limited["standings"]] == ["arc-alpha", "arc-gamma"]


def _size(res: Any) -> int:
    return len(json.dumps(res, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def test_twenty_rows_and_four_kib_enforced_on_multibyte_worst_case():
    _, src, _, out_s = _load()
    snap = _upstream()
    names = [f"a{i:02d}" + "\u4e2d" * 29 for i in range(25)]  # 32 chars, 3 bytes per CJK char in UTF-8
    snap["archiver_order"] = names
    snap["aggregate_overall"] = {n: 1 - 1 / (i + 7) for i, n in enumerate(names)}  # long float reprs
    snap["task"] = "\u4e2d" * 64
    snap["corpora"] = ["\u4e2d" * 32] * 8
    res, _ = _run(src, {"limit": 20}, snap)
    _valid(out_s, res)
    assert _size(res) <= 4096
    # 20 worst-case rows cannot fit: the lowest-ranked rows are dropped, kept rows unchanged, and it is flagged
    assert 1 <= len(res["standings"]) < 20
    assert res["complete"] is False
    assert [r["archiver"] for r in res["standings"]] == names[: len(res["standings"])]

    # 25 rows available, limit 20 without multibyte pressure: exactly 20, ranks 1..20, complete
    plain = _upstream()
    pn = [f"p{i:02d}" for i in range(25)]
    plain["archiver_order"] = pn
    plain["aggregate_overall"] = {n: 0.1 + i / 100 for i, n in enumerate(pn)}
    res2, _ = _run(src, {"limit": 20}, plain)
    _valid(out_s, res2)
    assert [r["rank"] for r in res2["standings"]] == list(range(1, 21))
    assert res2["complete"] is True
    assert _size(res2) <= 4096


def test_complete_false_only_when_rows_are_dropped_to_fit_the_bound():
    _, src, _, _ = _load()
    # a smaller limit is a caller choice, not a bound truncation
    res, _ = _run(src, {"limit": 1}, _upstream())
    assert len(res["standings"]) == 1 and res["complete"] is True


def test_code_sha_projects_leading_40_hex_from_tagged_value():
    _, src, _, out_s = _load()
    snap = _upstream()
    live = "9f2c4a1b8d3e5f60718293a4b5c6d7e8f9012345+tag:v0.3.2+cli-sha256:" + "ab" * 32
    snap["code_sha"] = live
    res, _ = _run(src, {}, snap)
    _valid(out_s, res)
    assert res["code_sha"] == "9f2c4a1b8d3e5f60718293a4b5c6d7e8f9012345"
    assert "tag:" not in json.dumps(res) and "cli-sha256" not in json.dumps(res)
    snap["code_sha"] = "9f2c4a1b8d3e5f60718293a4b5c6d7e8f9012345"  # bare 40 hex also works
    res2, _ = _run(src, {}, snap)
    assert res2["code_sha"] == snap["code_sha"]


@pytest.mark.parametrize(
    "bad_sha",
    [
        "",
        "not-a-sha",
        "0123456789ABCDEF0123456789ABCDEF01234567+tag:v1",  # uppercase hex is not lowercase hex
        "0123456789abcdef0123456789abcdef0123456+tag:v1",  # only 39 hex before the marker
        "g123456789abcdef0123456789abcdef01234567",
        "+tag:v0.3.2+0123456789abcdef0123456789abcdef01234567",
        12345,
        None,
    ],
)
def test_malformed_code_sha_is_an_error_never_invented(bad_sha):
    _, src, _, _ = _load()
    _fails(src, _mut(lambda s: s.update(code_sha=bad_sha)))


@pytest.mark.parametrize("bad_input", [{"limit": 0}, {"limit": 21}, {"limit": 1.5}, {"limit": "5"}])
def test_step_rejects_out_of_range_limit(bad_input):
    _, src, _, _ = _load()
    _fails(src, _upstream(), bad_input)


def _mut(fn):
    s = _upstream()
    fn(s)
    return s


@pytest.mark.parametrize(
    "snapshot",
    [
        None,
        [],
        {},
        _mut(lambda s: s.pop("aggregate_overall")),
        _mut(lambda s: s.update(task="")),
        _mut(lambda s: s.update(generated="24 July 2026")),
        _mut(lambda s: s.update(corpora=[f"c{i}" for i in range(9)])),
        _mut(lambda s: s.update(corpora=[3])),
        _mut(lambda s: s.update(archiver_order=[])),
        _mut(lambda s: s.update(archiver_order=["arc-alpha", "arc-alpha"])),
        _mut(lambda s: s["aggregate_overall"].update({"unlisted": 0.5})),
        _mut(lambda s: s["aggregate_overall"].update({"arc-alpha": "0.2"})),
        _mut(lambda s: s["aggregate_overall"].update({"arc-alpha": 0})),
        _mut(lambda s: s["aggregate_overall"].update({"arc-alpha": 11})),
        _mut(lambda s: s["aggregate_overall"].update({"arc-alpha": -0.1})),
        _mut(lambda s: s.update(aggregate_overall={n: None for n in s["archiver_order"]})),
    ],
)
def test_schema_invalid_upstream_shape_is_an_error_not_an_empty_success(snapshot):
    _, src, _, _ = _load()
    _fails(src, snapshot)


def _gateway(tmp_path: Path, handler):
    pytest.importorskip("quickjs")
    pytest.importorskip("custodium")
    import httpx
    from custodium.adapters_http_projected import HttpProjectedReadAdapter
    from custodium.catalog import Catalog
    from custodium.gateway import Gateway
    from custodium.ports import FilePolicy, MemorySecrets

    requests: list[Any] = []

    def counting(request: "httpx.Request") -> "httpx.Response":
        requests.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(counting), follow_redirects=False)
    adapter = HttpProjectedReadAdapter(client=client)

    cat = Catalog(tmp_path / "cubrim.db")
    open_obj = {"type": "object"}
    cat.register_interface(
        {
            "interface_id": IFACE,
            "risk_class": "read",
            "idempotency": "read_only",
            "input_schema": {"type": "object", "additionalProperties": False, "properties": {}},
            "output_schema": open_obj,
        }
    )
    fields = {k: k for k in ("task", "generated", "code_sha", "corpora", "archiver_order", "aggregate_overall")}
    cat.register_project(
        {
            "namespace": "arcana",
            "project_id": "cubrim",
            "title": "Cubrim World Benchmark",
            "purpose": "Synthetic host operation for the standings program test",
            "operations": [
                {
                    "operation_id": "cubrim.benchmark.world_snapshot",
                    "version": "1",
                    "doc": {"title": "World benchmark snapshot", "purpose": "Projected public benchmark snapshot"},
                    "exec": {
                        "implements": IFACE,
                        "risk_class": "read",
                        "idempotency": "read_only",
                        "required_capabilities": [SCOPE],
                        "input_schema": {"type": "object", "additionalProperties": False, "properties": {}},
                        "output_schema": open_obj,
                        "adapter": {
                            "kind": "http_projected",
                            "config": {
                                "base_url": "https://cubrim.example",
                                "path": "/api/world-benchmark",
                                "timeout_s": 5,
                                "max_retries": 0,
                                "max_upstream_bytes": 1048576,
                                "max_output_bytes": 65536,
                                "exact_status_200": True,
                                "projection": {"kind": "select_fields", "fields": fields},
                            },
                        },
                    },
                }
            ],
        }
    )
    m, src, in_s, out_s = _load()
    cat.register_program(
        {
            "program_id": m["program_id"],
            "revision": m["revision"],
            "title": m["title"],
            "purpose": m["purpose"],
            "requires": [d["ref"] for d in m["dependencies"]],
            "max_risk_class": m["effects"]["max_risk_class"],
            "limits": m["budgets"],
            "input_schema": in_s,
            "output_schema": out_s,
        },
        src,
    )
    policy = FilePolicy(
        {
            "arcana/reader": {
                "projects": {"cubrim": ["read"]},
                "programs": [m["program_id"]],
                "capabilities": [SCOPE],
            },
            "arcana/noscope": {
                "projects": {"cubrim": ["read"]},
                "programs": [m["program_id"]],
                "capabilities": [],
            },
        }
    )
    gw = Gateway(cat, policy, MemorySecrets({}), {"http_projected": adapter})
    return gw, requests, out_s


def _exec(gw, actor, arguments):
    return gw.execute(actor, {"program_id": "cubrim.benchmark.get_overall_standings", "arguments": arguments})


def _json_response(body: Any, status: int = 200):
    import httpx

    return httpx.Response(status, json=body)


def test_gateway_dispatch_happy_path_and_scope_denial_with_zero_upstream_requests(tmp_path):
    from custodium.errors import AUTHZ_DENIED, INVALID_ARGUMENTS, CustodiumError
    from custodium.ports import Actor

    gw, requests, out_s = _gateway(tmp_path, lambda r: _json_response({**_upstream(), "files": ["x"] * 50, "timing_runs": [1]}))
    reader = Actor(actor_id="reader", namespace="arcana")
    noscope = Actor(actor_id="noscope", namespace="arcana")

    env = _exec(gw, reader, {"limit": 3})
    result = env["result"]
    _valid(out_s, result)
    assert [r["rank"] for r in result["standings"]] == [1, 2, 3]
    assert len(requests) == 1 and str(requests[0].url) == "https://cubrim.example/api/world-benchmark"
    assert "files" not in json.dumps(result) and "timing_runs" not in json.dumps(result)
    assert "settings" not in json.dumps(result) and result["complete"] is True
    assert result["code_sha"] == "0123456789abcdef0123456789abcdef01234567"
    assert len(json.dumps(result, ensure_ascii=False).encode("utf-8")) <= 4096

    # missing scope: refused, no further upstream request
    before = len(requests)
    with pytest.raises(CustodiumError) as exc:
        _exec(gw, noscope, {})
    assert exc.value.code == AUTHZ_DENIED
    assert len(requests) == before

    # schema-invalid input: refused before any upstream request
    for bad in ({"limit": 0}, {"limit": 21}, {"extra": 1}):
        with pytest.raises(CustodiumError) as exc2:
            _exec(gw, reader, bad)
        assert exc2.value.code == INVALID_ARGUMENTS
    assert len(requests) == before


def _error_case(tmp_path, handler, code="UPSTREAM_ERROR"):
    from custodium.errors import CustodiumError
    from custodium.ports import Actor

    gw, requests, _ = _gateway(tmp_path, handler)
    reader = Actor(actor_id="reader", namespace="arcana")
    with pytest.raises(CustodiumError) as exc:
        _exec(gw, reader, {})
    assert len(requests) == 1
    assert exc.value.code == code
    return exc.value


def test_gateway_upstream_503_is_an_error(tmp_path):
    err = _error_case(tmp_path, lambda r: _json_response({"error": "temporarily_unavailable"}, 503))
    assert err.code


def test_gateway_upstream_non_json_is_an_error(tmp_path):
    import httpx

    err = _error_case(tmp_path, lambda r: httpx.Response(200, content=b"<html>not json</html>"))
    assert err.code


def test_gateway_upstream_empty_object_is_an_error(tmp_path):
    err = _error_case(tmp_path, lambda r: _json_response({}))
    assert err.code


def test_gateway_upstream_empty_body_is_an_error(tmp_path):
    import httpx

    err = _error_case(tmp_path, lambda r: httpx.Response(200, content=b""))
    assert err.code


def test_gateway_upstream_schema_invalid_shape_is_an_error(tmp_path):
    snap = _upstream()
    snap["aggregate_overall"]["arc-alpha"] = "bad"
    err = _error_case(tmp_path, lambda r: _json_response(snap), code="PROGRAM_FAILED")
    assert err.code


def test_gateway_upstream_over_read_cap_is_an_error(tmp_path):
    import httpx

    err = _error_case(tmp_path, lambda r: httpx.Response(200, content=b"{" + b" " * (1048576 + 1) + b"}"))
    assert err.code
