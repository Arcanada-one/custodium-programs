"""Behavioral QuickJS and Gateway.execute tests for kb.projection.lookup/2 (KB-01)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
KB_R2 = ROOT / "programs/kb/kb.projection.lookup/revisions/2"


def _load_kb_r2() -> tuple[dict, str, dict, dict]:
    manifest = json.loads((KB_R2 / "manifest.json").read_text(encoding="utf-8"))
    source = (KB_R2 / manifest["entrypoint"]).read_text(encoding="utf-8")
    in_schema = json.loads((KB_R2 / manifest["input_schema"]).read_text(encoding="utf-8"))
    out_schema = json.loads((KB_R2 / manifest["output_schema"]).read_text(encoding="utf-8"))
    return manifest, source, in_schema, out_schema


def _assert_schema_valid(schema: dict, instance: Any) -> None:
    sys.path.insert(0, str(ROOT / "tools"))
    import schema_policy

    errs = list(schema_policy.closed_validator(schema).iter_errors(instance))
    assert not errs, [f"{list(e.path)}: {e.message}" for e in errs]


def _run_quickjs(source: str, program_input: dict, handler) -> tuple[dict, list[dict]]:
    quickjs = pytest.importorskip("quickjs")
    ctx = quickjs.Context()
    ctx.eval(source)
    state = {"round": 0, "results": [], "memo": None}
    recorded: list[dict] = []
    for _ in range(8):
        out = json.loads(ctx.eval(f"JSON.stringify(step({json.dumps(program_input)}, {json.dumps(state)}))"))
        if "result" in out:
            return out["result"], recorded
        results = []
        for c in out["calls"]:
            recorded.append(c)
            results.append(handler(c))
        state = {"round": state["round"] + 1, "results": results, "memo": out.get("memo")}
    raise AssertionError("step() exceeded max rounds")


def test_kb_r2_active_results_and_revoked_archived_incompatible_filtering():
    _, source, in_schema, out_schema = _load_kb_r2()
    inp = {
        "project_id": "kb-search",
        "namespace": "workspace.kb",
        "query": "catalog",
        "kind": "program",
        "limit": 10,
        "requireFreshGeneration": True,
    }
    _assert_schema_valid(in_schema, inp)

    res, calls = _run_quickjs(
        source,
        inp,
        lambda c: {
            "generation": "cat-7-abcdef0123456789",
            "items": [
                {"id": "prog:active-1", "kind": "program", "revision": "2", "owner": "team-a", "visibility": "workspace"},
                {"id": "prog:revoked-1", "kind": "program", "revision": "1", "owner": "team-a", "revoked": True},
                {"id": "prog:archived-1", "kind": "program", "revision": "1", "owner": "team-a", "archived": True},
                {"id": "prog:incompat-1", "kind": "program", "revision": "1", "owner": "team-a", "incompatible": True},
            ],
        },
    )
    _assert_schema_valid(out_schema, res)
    assert len(calls) == 1
    assert calls[0]["interface"] == "kb.projection.search/1"
    assert calls[0]["project_id"] == "kb-search"
    assert res["status"] == "ok"
    assert res["project_id"] == "kb-search"
    assert res["generation"] == "cat-7-abcdef0123456789"
    assert len(res["records"]) == 1
    assert res["records"][0]["id"] == "prog:active-1"
    assert res["records"][0]["admitted_for_execution"] is False


def test_kb_r2_stale_unavailable_denied_and_malformed_fail_closed():
    _, source, _, out_schema = _load_kb_r2()
    inp = {
        "project_id": "kb-search",
        "namespace": "workspace.kb",
        "query": "catalog",
        "requireFreshGeneration": True,
    }

    # Stale index -> stale_unavailable
    res_stale, _ = _run_quickjs(
        source,
        inp,
        lambda c: {"stale": True, "generation": "cat-6-old", "items": [], "reason": "index lag"},
    )
    _assert_schema_valid(out_schema, res_stale)
    assert res_stale["status"] == "stale_unavailable" and res_stale["records"] == []

    # Unavailable index -> stale_unavailable
    res_unavail, _ = _run_quickjs(
        source,
        inp,
        lambda c: {"unavailable": True, "generation": "", "reason": "503 upstream"},
    )
    _assert_schema_valid(out_schema, res_unavail)
    assert res_unavail["status"] == "stale_unavailable" and res_unavail["records"] == []

    # Denied -> denied
    res_denied, _ = _run_quickjs(
        source,
        inp,
        lambda c: {"denied": True, "reason": "cross-namespace denied"},
    )
    _assert_schema_valid(out_schema, res_denied)
    assert res_denied["status"] == "denied" and res_denied["records"] == []

    # Malformed (missing generation or unsupported kind) -> failed
    res_nogen, _ = _run_quickjs(source, inp, lambda c: {"items": []})
    _assert_schema_valid(out_schema, res_nogen)
    assert res_nogen["status"] == "failed" and res_nogen["records"] == []

    res_badkind, _ = _run_quickjs(
        source,
        inp,
        lambda c: {
            "generation": "cat-7",
            "items": [{"id": "x", "kind": "credential", "revision": "1", "owner": "a"}],
        },
    )
    _assert_schema_valid(out_schema, res_badkind)
    assert res_badkind["status"] == "failed" and res_badkind["records"] == []


def test_kb_r2_executes_through_custodium_gateway_and_enforces_project_id_and_authz(tmp_path):
    custodium = pytest.importorskip("custodium")
    from custodium.catalog import Catalog
    from custodium.errors import ARGUMENTS_REQUIRED, AUTHZ_DENIED, INVALID_ARGUMENTS, CustodiumError
    from custodium.gateway import Gateway
    from custodium.ports import Actor, FilePolicy, MemorySecrets

    assert custodium.TOOL_NAMES == ("custodium.search", "custodium.describe", "custodium.execute")

    cat = Catalog(tmp_path / "kb-r2.db")
    open_obj = {"type": "object"}
    cat.register_interface({
        "interface_id": "kb.projection.search/1",
        "risk_class": "read",
        "idempotency": "read_only",
        "input_schema": open_obj,
        "output_schema": open_obj,
    })
    cat.register_project({
        "namespace": "workspace.kb",
        "project_id": "kb-search",
        "title": "KB Projection Search",
        "purpose": "Synthetic KB projection search adapter fixture",
        "operations": [
            {
                "operation_id": "projection_search",
                "version": "1",
                "doc": {"title": "Search KB projections", "purpose": "Search non-authorizing KB projections"},
                "exec": {
                    "implements": "kb.projection.search/1",
                    "risk_class": "read",
                    "idempotency": "read_only",
                    "input_schema": open_obj,
                    "output_schema": open_obj,
                    "adapter": {"kind": "kb_stub", "config": {}},
                },
            }
        ],
    })

    m_raw, src, in_s, out_s = _load_kb_r2()
    cat.register_program(
        {
            "program_id": m_raw["program_id"],
            "revision": m_raw["revision"],
            "title": m_raw["title"],
            "purpose": m_raw["purpose"],
            "requires": [d["ref"] for d in m_raw["dependencies"]],
            "max_risk_class": m_raw["effects"]["max_risk_class"],
            "limits": m_raw["budgets"],
            "input_schema": in_s,
            "output_schema": out_s,
        },
        src,
    )

    state_box = {"mode": "ok", "calls": 0}

    class KbStubAdapter:
        def invoke(self, operation, args, ctx):
            state_box["calls"] += 1
            if state_box["mode"] == "stale":
                return {"stale": True, "generation": "cat-1-stale", "items": [], "reason": "missed event"}
            if state_box["mode"] == "denied":
                return {"denied": True, "reason": "namespace denied"}
            return {
                "generation": "cat-2-fresh",
                "items": [
                    {"id": "prog:demo-1", "kind": "program", "revision": "1", "owner": "team-kb", "visibility": "workspace"},
                    {"id": "prog:revoked-1", "kind": "program", "revision": "1", "owner": "team-kb", "revoked": True},
                ],
            }

        def reconcile(self, operation, args, ctx):
            return (False, None)

    policy = FilePolicy(
        actors={
            "workspace.kb/reader": {
                "projects": {"kb-search": ["read"]},
                "programs": ["kb.projection.lookup"],
            },
            "other.ns/outsider": {
                "projects": {},
                "programs": ["kb.projection.lookup"],
            },
        }
    )
    gw = Gateway(cat, policy, MemorySecrets({}), {"kb_stub": KbStubAdapter()})
    reader = Actor(actor_id="reader", namespace="workspace.kb")
    outsider = Actor(actor_id="outsider", namespace="other.ns")

    # 1. Missing project_id fails closed at Gateway argument validation with 0 adapter calls
    with pytest.raises(CustodiumError) as exc_missing:
        gw.execute(
            reader,
            {
                "program_id": "kb.projection.lookup",
                "arguments": {"namespace": "workspace.kb", "query": "demo"},
            },
        )
    assert exc_missing.value.code in (ARGUMENTS_REQUIRED, INVALID_ARGUMENTS)
    assert state_box["calls"] == 0

    # 2. Normal active projection lookup via Gateway.execute filters revoked & sets admitted_for_execution=False
    out_ok = gw.execute(
        reader,
        {
            "program_id": "kb.projection.lookup",
            "arguments": {"project_id": "kb-search", "namespace": "workspace.kb", "query": "demo", "kind": "program"},
        },
    )
    assert out_ok["state"] == "succeeded"
    assert out_ok["result"]["status"] == "ok"
    assert out_ok["result"]["project_id"] == "kb-search"
    assert [r["id"] for r in out_ok["result"]["records"]] == ["prog:demo-1"]
    assert out_ok["result"]["records"][0]["admitted_for_execution"] is False

    # 3. Degraded stale path via Gateway.execute
    state_box["mode"] = "stale"
    out_stale = gw.execute(
        reader,
        {
            "program_id": "kb.projection.lookup",
            "arguments": {"project_id": "kb-search", "namespace": "workspace.kb", "query": "demo"},
        },
    )
    assert out_stale["state"] == "succeeded"
    assert out_stale["result"]["status"] == "stale_unavailable"
    assert out_stale["result"]["records"] == []

    # 4. Denied upstream path via Gateway.execute
    state_box["mode"] = "denied"
    out_denied = gw.execute(
        reader,
        {
            "program_id": "kb.projection.lookup",
            "arguments": {"project_id": "kb-search", "namespace": "workspace.kb", "query": "demo"},
        },
    )
    assert out_denied["state"] == "succeeded"
    assert out_denied["result"]["status"] == "denied"
    assert out_denied["result"]["records"] == []

    # 5. Unauthorized outsider cannot access kb-search (0 new adapter calls)
    before = state_box["calls"]
    state_box["mode"] = "ok"
    with pytest.raises(CustodiumError) as exc_out:
        gw.execute(
            outsider,
            {
                "program_id": "kb.projection.lookup",
                "arguments": {"project_id": "kb-search", "namespace": "workspace.kb", "query": "demo"},
            },
        )
    assert exc_out.value.code in ("NOT_FOUND", AUTHZ_DENIED)
    assert state_box["calls"] == before
