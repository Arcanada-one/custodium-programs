"""Behavioral QuickJS and Gateway integration tests for PORT-01 r3 (5-port) and MAIL-01 r1 packages."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent

PORT_R3 = ROOT / "programs/port/port.contributor.catalog/revisions/3"
MAIL_R1 = ROOT / "programs/mail/mail.collective.read/revisions/1"


def _load_pkg(pkg_dir: Path) -> tuple[dict, str, dict, dict]:
    manifest = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
    source = (pkg_dir / manifest["entrypoint"]).read_text(encoding="utf-8")
    in_schema = json.loads((pkg_dir / manifest["input_schema"]).read_text(encoding="utf-8"))
    out_schema = json.loads((pkg_dir / manifest["output_schema"]).read_text(encoding="utf-8"))
    return manifest, source, in_schema, out_schema


def _run_quickjs(source: str, program_input: dict, handler, *, resume_state: dict | None = None) -> tuple[dict, list[dict]]:
    quickjs = pytest.importorskip("quickjs")
    ctx = quickjs.Context()
    ctx.eval(source)
    state = resume_state if resume_state is not None else {"round": 0, "results": [], "memo": None}
    recorded_calls: list[dict] = []
    for _ in range(16):
        raw = ctx.eval(f"JSON.stringify(step({json.dumps(program_input)}, {json.dumps(state)}))")
        out = json.loads(raw)
        assert isinstance(out, dict) and (("result" in out) != ("calls" in out)), out
        if "result" in out:
            return out["result"], recorded_calls
        calls = out["calls"]
        assert isinstance(calls, list) and len(calls) > 0
        results = []
        for c in calls:
            recorded_calls.append(c)
            results.append(handler(c))
        state = {"round": state["round"] + 1, "results": results, "memo": out.get("memo")}
    raise AssertionError("step() exceeded max rounds")


def _assert_schema_valid(schema: dict, instance: Any) -> None:
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    import schema_policy

    validator = schema_policy.closed_validator(schema)
    errs = list(validator.iter_errors(instance))
    assert not errs, [f"{list(e.path)}: {e.message}" for e in errs]


# ==============================================================================
# PORT-01 revision 3: 5 equivalent ports (identity, search, knowledge, model, provider)
# ==============================================================================

def _default_port_handlers(
    *,
    principal: str = "contrib.alpha/dev-1",
    namespace: str = "contrib.alpha",
    overrides: dict[str, Any] | None = None,
):
    ov = overrides or {}

    def handle(call: dict) -> dict:
        iface = call["interface"]
        assert isinstance(call.get("project_id"), str) and call["project_id"], f"missing project_id on {iface}"
        if iface in ov:
            val = ov[iface]
            return val(call) if callable(val) else val
        if iface == "port.identity.whoami/1":
            return {"principal": principal, "namespace": namespace}
        if iface == "port.search.query/1":
            return {
                "generation": "search-gen-42",
                "hits": [
                    {"id": "kb:doc-1", "kind": "program", "revision": "1"},
                    {"id": "kb:doc-revoked", "kind": "program", "revision": "1"},
                ],
            }
        if iface == "port.knowledge.lookup/1":
            return {
                "generation": "kb-gen-7",
                "records": [
                    {"id": "kb:doc-1", "revision": "1", "owner": "contrib-team"},
                    {"id": "kb:doc-revoked", "revision": "1", "owner": "contrib-team", "revoked": True},
                    {"id": "kb:doc-archived", "revision": "1", "owner": "contrib-team", "archived": True},
                    {"id": "kb:doc-incompat", "revision": "1", "owner": "contrib-team", "incompatible": True},
                ],
            }
        if iface == "port.model.classify/1":
            cands = call["args"]["candidateIds"]
            return {
                "label": "catalog_read",
                "selectedId": cands[0] if cands else None,
                "deterministic": True,
                "paidCalls": 0,
            }
        if iface == "port.provider.list/1":
            return {
                "items": [
                    {"id": f"{namespace}:item-1", "label": "Alpha Doc 1"},
                    {"id": f"{namespace}:item-2", "label": "Alpha Doc 2"},
                ],
                "usedEquivalentRoute": False,
            }
        raise AssertionError(f"unexpected interface {iface}")

    return handle


def test_port_r3_exercises_all_five_ports_across_two_distinct_bindings():
    manifest, source, in_schema, out_schema = _load_pkg(PORT_R3)
    assert len(manifest["dependencies"]) == 5

    inp_a = {
        "project_id": "contrib-alpha",
        "namespace": "contrib.alpha",
        "providerBinding": "memory-store:alpha-v1",
        "modelBinding": "synthetic-classifier:alpha-v1",
        "query": "catalog docs",
        "prefix": "docs/",
        "limit": 10,
        "allowEquivalentFallback": False,
    }
    _assert_schema_valid(in_schema, inp_a)
    res_a, calls_a = _run_quickjs(source, inp_a, _default_port_handlers())
    _assert_schema_valid(out_schema, res_a)
    assert res_a["status"] == "ok"
    assert res_a["portsExercised"] == ["identity", "search", "knowledge", "model", "provider"]
    assert [c["interface"] for c in calls_a] == [
        "port.identity.whoami/1",
        "port.search.query/1",
        "port.knowledge.lookup/1",
        "port.model.classify/1",
        "port.provider.list/1",
    ]
    assert all(c["project_id"] == "contrib-alpha" for c in calls_a)
    assert res_a["modelSummary"]["paidCalls"] == 0
    assert res_a["modelSummary"]["deterministic"] is True
    assert len(res_a["knowledgeRecords"]) == 1
    assert res_a["knowledgeRecords"][0]["admittedForExecution"] is False
    assert res_a["usedEquivalentRoute"] is False

    # Same immutable source reused on distinct project/namespace/provider/model with admitted equivalent route
    inp_b = {
        "project_id": "contrib-beta",
        "namespace": "contrib.beta",
        "providerBinding": "sqlite-store:beta-v2",
        "modelBinding": "synthetic-classifier:beta-v2",
        "query": "catalog notes",
        "limit": 5,
        "allowEquivalentFallback": True,
    }
    _assert_schema_valid(in_schema, inp_b)
    res_b, calls_b = _run_quickjs(
        source,
        inp_b,
        _default_port_handlers(
            principal="contrib.beta/dev-2",
            namespace="contrib.beta",
            overrides={
                "port.provider.list/1": {
                    "items": [{"id": "contrib.beta:note-1", "label": "Beta Note 1"}],
                    "usedEquivalentRoute": True,
                    "admittedEquivalent": True,
                    "equivalentBinding": "equiv-store:beta-mirror",
                }
            },
        ),
    )
    _assert_schema_valid(out_schema, res_b)
    assert res_b["status"] == "ok"
    assert res_b["project_id"] == "contrib-beta"
    assert res_b["principal"] == "contrib.beta/dev-2"
    assert res_b["usedEquivalentRoute"] is True
    assert res_b["equivalentBinding"] == "equiv-store:beta-mirror"
    assert all(c["project_id"] == "contrib-beta" for c in calls_b)


@pytest.mark.parametrize(
    "denied_iface, expected_calls, expected_ports",
    [
        ("port.identity.whoami/1", 1, ["identity"]),
        ("port.search.query/1", 2, ["identity", "search"]),
        ("port.knowledge.lookup/1", 3, ["identity", "search", "knowledge"]),
        ("port.model.classify/1", 4, ["identity", "search", "knowledge", "model"]),
        ("port.provider.list/1", 5, ["identity", "search", "knowledge", "model", "provider"]),
    ],
)
def test_port_r3_denial_at_each_of_five_ports_stops_immediately(denied_iface, expected_calls, expected_ports):
    _, source, _, out_schema = _load_pkg(PORT_R3)
    inp = {
        "project_id": "contrib-alpha",
        "namespace": "contrib.alpha",
        "providerBinding": "memory-store:alpha-v1",
        "modelBinding": "synthetic-classifier:alpha-v1",
        "query": "docs",
    }
    res, calls = _run_quickjs(
        source,
        inp,
        _default_port_handlers(overrides={denied_iface: {"denied": True, "reason": f"denied at {denied_iface}"}}),
    )
    _assert_schema_valid(out_schema, res)
    assert res["status"] == "denied"
    assert res["items"] == []
    assert res["portsExercised"] == expected_ports
    assert len(calls) == expected_calls


def test_port_r3_refuses_namespace_mismatch_stale_knowledge_and_nonzero_paid_calls():
    _, source, _, out_schema = _load_pkg(PORT_R3)
    inp = {
        "project_id": "contrib-alpha",
        "namespace": "contrib.alpha",
        "providerBinding": "memory-store:alpha-v1",
        "modelBinding": "synthetic-classifier:alpha-v1",
        "query": "docs",
    }

    # 1. Identity namespace mismatch -> denied before search
    res_ns, calls_ns = _run_quickjs(
        source,
        inp,
        _default_port_handlers(overrides={"port.identity.whoami/1": {"principal": "x/y", "namespace": "other.ns"}}),
    )
    _assert_schema_valid(out_schema, res_ns)
    assert res_ns["status"] == "denied" and len(calls_ns) == 1

    # 2. Stale knowledge -> unavailable before model
    res_stale, calls_stale = _run_quickjs(
        source,
        inp,
        _default_port_handlers(overrides={"port.knowledge.lookup/1": {"stale": True, "generation": "old", "records": []}}),
    )
    _assert_schema_valid(out_schema, res_stale)
    assert res_stale["status"] == "unavailable" and len(calls_stale) == 3

    # 3. Non-zero paidCalls in portable synthetic model -> denied before provider
    res_paid, calls_paid = _run_quickjs(
        source,
        inp,
        _default_port_handlers(
            overrides={
                "port.model.classify/1": {
                    "label": "catalog_read",
                    "selectedId": "kb:doc-1",
                    "deterministic": True,
                    "paidCalls": 1,
                }
            }
        ),
    )
    _assert_schema_valid(out_schema, res_paid)
    assert res_paid["status"] == "denied" and len(calls_paid) == 4


def test_port_r3_c619_contradictory_and_unadmitted_fallback_refused():
    _, source, _, out_schema = _load_pkg(PORT_R3)

    # Contradictory: allowEquivalentFallback=false but provider returns usedEquivalentRoute=true
    inp_false = {
        "project_id": "contrib-alpha",
        "namespace": "contrib.alpha",
        "providerBinding": "memory-store:alpha-v1",
        "modelBinding": "synthetic-classifier:alpha-v1",
        "query": "docs",
        "allowEquivalentFallback": False,
    }
    res1, _ = _run_quickjs(
        source,
        inp_false,
        _default_port_handlers(
            overrides={
                "port.provider.list/1": {
                    "items": [{"id": "leak", "label": "Leaked"}],
                    "usedEquivalentRoute": True,
                    "admittedEquivalent": True,
                    "equivalentBinding": "equiv:1",
                }
            }
        ),
    )
    _assert_schema_valid(out_schema, res1)
    assert res1["status"] == "denied" and res1["items"] == [] and res1["usedEquivalentRoute"] is False

    # Unadmitted equivalent: allowEquivalentFallback=true but admittedEquivalent is missing/false
    inp_true = dict(inp_false, allowEquivalentFallback=True)
    res2, _ = _run_quickjs(
        source,
        inp_true,
        _default_port_handlers(
            overrides={
                "port.provider.list/1": {
                    "items": [{"id": "leak", "label": "Unadmitted"}],
                    "usedEquivalentRoute": True,
                    "admittedEquivalent": False,
                    "equivalentBinding": "rogue:1",
                }
            }
        ),
    )
    _assert_schema_valid(out_schema, res2)
    assert res2["status"] == "denied" and res2["items"] == [] and res2["usedEquivalentRoute"] is False

    # Unavailable provider stops cleanly
    res3, _ = _run_quickjs(
        source,
        inp_false,
        _default_port_handlers(overrides={"port.provider.list/1": {"unavailable": True, "reason": "down"}}),
    )
    _assert_schema_valid(out_schema, res3)
    assert res3["status"] == "unavailable" and res3["items"] == []


@pytest.mark.parametrize("round_num", [2, 3, 4, 5])
def test_port_r3_missing_principal_in_resume_state_fails_closed(round_num):
    _, source, _, out_schema = _load_pkg(PORT_R3)
    inp = {
        "project_id": "contrib-alpha",
        "namespace": "contrib.alpha",
        "providerBinding": "memory-store:alpha-v1",
        "modelBinding": "synthetic-classifier:alpha-v1",
        "query": "docs",
    }
    res, calls = _run_quickjs(
        source,
        inp,
        _default_port_handlers(),
        resume_state={"round": round_num, "results": [{}], "memo": {}},
    )
    _assert_schema_valid(out_schema, res)
    assert res["status"] == "denied" and res["items"] == [] and calls == []


# ==============================================================================
# MAIL-01 revision 1: Collective mailbox bounded non-mutating reads
# ==============================================================================

def _sample_msg(mid: int, *, kind: str = "message", to_agent: str | None = None, thread_id: int | None = None) -> dict:
    m = {
        "id": mid,
        "channel": "general",
        "from_agent": "gamma",
        "to_agent": to_agent,
        "kind": kind,
        "thread_id": thread_id or mid,
        "in_reply_to": None,
        "body": f"synthetic-{mid}",
        "created_at": "2026-12-01T00:00:00Z",
    }
    if kind == "task":
        m.update({"status": "open", "assignee": "beta", "result": None, "updated_at": "2026-12-01T00:00:00Z"})
    return m


def test_mail_r1_unread_peek_honest_completeness_and_no_caller_peek_arg():
    _, source, in_schema, out_schema = _load_pkg(MAIL_R1)

    # C57 U04 pattern: beta/general/limit 2 returns ids [3, 5], count 2, remaining 3 -> complete=False, no cursor
    inp = {"project_id": "collective-mailbox", "operation": "unread_peek", "channel": "general", "limit": 2}
    _assert_schema_valid(in_schema, inp)
    res, calls = _run_quickjs(
        source,
        inp,
        lambda c: {
            "agent": "beta",
            "messages": [_sample_msg(3, to_agent="beta"), _sample_msg(5)],
            "count": 2,
            "remaining": 3,
        },
    )
    _assert_schema_valid(out_schema, res)
    assert len(calls) == 1
    assert calls[0]["interface"] == "mail.collective.messages.unread_peek/1"
    assert calls[0]["project_id"] == "collective-mailbox"
    assert "peek" not in calls[0]["args"] and "agent" not in calls[0]["args"]
    assert res["status"] == "ok"
    assert res["count"] == 2 and res["remaining"] == 3
    assert res["complete"] is False
    assert res["continuationSupported"] is False
    assert res["nextBeforeId"] is None
    assert res["peekEnforced"] is True

    # Full unread page: count == remaining -> complete=True
    res_full, _ = _run_quickjs(
        source,
        inp,
        lambda c: {"agent": "beta", "messages": [_sample_msg(3, to_agent="beta")], "count": 1, "remaining": 1},
    )
    _assert_schema_valid(out_schema, res_full)
    assert res_full["complete"] is True and res_full["nextBeforeId"] is None


def test_mail_r1_list_pagination_completeness_and_before_id_guard():
    _, source, in_schema, out_schema = _load_pkg(MAIL_R1)

    # Full page (len == limit) -> complete=False, nextBeforeId = min returned id
    inp_full = {"project_id": "collective-mailbox", "operation": "list", "channel": "general", "limit": 2, "before_id": 10}
    _assert_schema_valid(in_schema, inp_full)
    res, calls = _run_quickjs(source, inp_full, lambda c: [_sample_msg(4), _sample_msg(7)])
    _assert_schema_valid(out_schema, res)
    assert calls[0]["interface"] == "mail.collective.messages.list/1"
    assert res["complete"] is False and res["continuationSupported"] is True and res["nextBeforeId"] == 4

    # Partial page (len < limit) -> complete=True, nextBeforeId=None
    res_partial, _ = _run_quickjs(source, inp_full, lambda c: [_sample_msg(2)])
    _assert_schema_valid(out_schema, res_partial)
    assert res_partial["complete"] is True and res_partial["nextBeforeId"] is None

    # Violating before_id bound (returned id >= before_id) -> fails closed
    res_bad, _ = _run_quickjs(source, inp_full, lambda c: [_sample_msg(10)])
    _assert_schema_valid(out_schema, res_bad)
    assert res_bad["status"] == "failed" and res_bad["messages"] == []


def test_mail_r1_get_and_thread_projection_and_fail_closed_controls():
    _, source, in_schema, out_schema = _load_pkg(MAIL_R1)

    # Ordinary message omits task fields; task message retains them (C57)
    inp_get = {"project_id": "collective-mailbox", "operation": "get", "message_id": 9}
    _assert_schema_valid(in_schema, inp_get)
    res_task, _ = _run_quickjs(source, inp_get, lambda c: _sample_msg(9, kind="task"))
    _assert_schema_valid(out_schema, res_task)
    assert res_task["status"] == "ok" and res_task["messages"][0]["status"] == "open"

    inp_ord = {"project_id": "collective-mailbox", "operation": "get", "message_id": 2}
    res_ord, _ = _run_quickjs(source, inp_ord, lambda c: _sample_msg(2, kind="message"))
    _assert_schema_valid(out_schema, res_ord)
    assert "status" not in res_ord["messages"][0]

    # Thread lookup (C57: alpha sees [4, 10], beta sees [4]; invisible anchor -> not_found)
    inp_thread = {"project_id": "collective-mailbox", "operation": "thread", "thread_id": 4}
    _assert_schema_valid(in_schema, inp_thread)
    res_thr, _ = _run_quickjs(
        source, inp_thread, lambda c: {"thread_id": 4, "messages": [_sample_msg(4, thread_id=4), _sample_msg(10, thread_id=4)]}
    )
    _assert_schema_valid(out_schema, res_thr)
    assert res_thr["status"] == "ok" and [m["id"] for m in res_thr["messages"]] == [4, 10]

    # Non-ascending IDs fail closed
    res_unsorted, _ = _run_quickjs(
        source, inp_thread, lambda c: {"thread_id": 4, "messages": [_sample_msg(10, thread_id=4), _sample_msg(4, thread_id=4)]}
    )
    _assert_schema_valid(out_schema, res_unsorted)
    assert res_unsorted["status"] == "failed" and res_unsorted["messages"] == []

    # Denied / not_found fail closed
    res_denied, _ = _run_quickjs(source, inp_thread, lambda c: {"denied": True, "reason": "forbidden"})
    _assert_schema_valid(out_schema, res_denied)
    assert res_denied["status"] == "denied" and res_denied["messages"] == []


# ==============================================================================
# Optional end-to-end Custodium Gateway integration (runs when custodium is installed)
# ==============================================================================

def test_port_r3_and_mail_r1_execute_through_custodium_gateway(tmp_path):
    custodium = pytest.importorskip("custodium")
    from custodium.catalog import Catalog
    from custodium.errors import AUTHZ_DENIED, INVALID_ARGUMENTS, CustodiumError
    from custodium.gateway import Gateway
    from custodium.ports import Actor, FilePolicy, MemorySecrets

    assert custodium.TOOL_NAMES == ("custodium.search", "custodium.describe", "custodium.execute")

    cat = Catalog(tmp_path / "cust.db")
    open_obj = {"type": "object"}
    open_any = {}

    # 1. Register the 5 PORT-01 interfaces + 2 distinct contributor projects
    port_ifaces = (
        "port.identity.whoami/1",
        "port.search.query/1",
        "port.knowledge.lookup/1",
        "port.model.classify/1",
        "port.provider.list/1",
    )
    for iid in port_ifaces:
        cat.register_interface({
            "interface_id": iid,
            "risk_class": "read",
            "idempotency": "read_only",
            "input_schema": open_obj,
            "output_schema": open_obj,
        })

    for pid, ns in (("contrib-alpha", "contrib.alpha"), ("contrib-beta", "contrib.beta")):
        ops = []
        for idx_i, iid in enumerate(port_ifaces):
            ops.append({
                "operation_id": f"port_op_{idx_i}",
                "version": "1",
                "doc": {"title": f"{pid} {iid}", "purpose": f"Portable {iid}"},
                "exec": {
                    "implements": iid,
                    "risk_class": "read",
                    "idempotency": "read_only",
                    "input_schema": open_obj,
                    "output_schema": open_obj,
                    "adapter": {"kind": "contrib_port", "config": {"iface": iid, "project": pid, "namespace": ns}},
                },
            })
        cat.register_project({
            "namespace": ns,
            "project_id": pid,
            "title": f"Contributor {pid}",
            "purpose": f"Portable contributor fixture {pid}",
            "operations": ops,
        })

    p_manifest_raw, p_source, p_in, p_out = _load_pkg(PORT_R3)
    cat.register_program(
        {
            "program_id": p_manifest_raw["program_id"],
            "revision": p_manifest_raw["revision"],
            "title": p_manifest_raw["title"],
            "purpose": p_manifest_raw["purpose"],
            "requires": [d["ref"] for d in p_manifest_raw["dependencies"]],
            "max_risk_class": p_manifest_raw["effects"]["max_risk_class"],
            "limits": p_manifest_raw["budgets"],
            "input_schema": p_in,
            "output_schema": p_out,
        },
        p_source,
    )

    # 2. Register the 4 MAIL-01 Collective interfaces + project
    mail_ifaces = (
        ("mail.collective.messages.list/1", "mail_list"),
        ("mail.collective.messages.unread_peek/1", "mail_unread_peek"),
        ("mail.collective.messages.get/1", "mail_get"),
        ("mail.collective.threads.get/1", "mail_thread"),
    )
    for iid, _ in mail_ifaces:
        cat.register_interface({
            "interface_id": iid,
            "risk_class": "read",
            "idempotency": "read_only",
            "input_schema": open_obj,
            "output_schema": open_any,
        })
    cat.register_project({
        "namespace": "collective",
        "project_id": "collective-mailbox",
        "title": "Collective Mailbox",
        "purpose": "Synthetic Collective mailbox read fixture",
        "operations": [
            {
                "operation_id": op_id,
                "version": "1",
                "doc": {"title": op_id, "purpose": f"Collective {op_id}"},
                "exec": {
                    "implements": iid,
                    "risk_class": "read",
                    "idempotency": "read_only",
                    "input_schema": open_obj,
                    "output_schema": open_any,
                    "adapter": {"kind": "mail_stub", "config": {"iface": iid}},
                },
            }
            for iid, op_id in mail_ifaces
        ],
    })

    m_manifest_raw, m_source, m_in, m_out = _load_pkg(MAIL_R1)
    cat.register_program(
        {
            "program_id": m_manifest_raw["program_id"],
            "revision": m_manifest_raw["revision"],
            "title": m_manifest_raw["title"],
            "purpose": m_manifest_raw["purpose"],
            "requires": [d["ref"] for d in m_manifest_raw["dependencies"]],
            "max_risk_class": m_manifest_raw["effects"]["max_risk_class"],
            "limits": m_manifest_raw["budgets"],
            "input_schema": m_in,
            "output_schema": m_out,
        },
        m_source,
    )

    mail_seen: list[tuple[str, str, dict]] = []

    class ContribPortAdapter:
        def invoke(self, operation, args, ctx):
            cfg = operation["exec"]["adapter"]["config"]
            h = _default_port_handlers(principal=ctx.actor.principal, namespace=cfg["namespace"])
            return h({"interface": cfg["iface"], "project_id": cfg["project"], "args": args})

        def reconcile(self, operation, args, ctx):
            return (False, None)

    class MailStubAdapter:
        def invoke(self, operation, args, ctx):
            iface = operation["exec"]["adapter"]["config"]["iface"]
            mail_seen.append((ctx.actor.principal, iface, dict(args)))
            if iface == "mail.collective.messages.unread_peek/1":
                return {
                    "agent": ctx.actor.actor_id,
                    "messages": [_sample_msg(3, to_agent=ctx.actor.actor_id), _sample_msg(5)],
                    "count": 2,
                    "remaining": 3,
                }
            if iface == "mail.collective.messages.list/1":
                return [_sample_msg(1), _sample_msg(2)]
            if iface == "mail.collective.messages.get/1":
                return _sample_msg(args["message_id"], kind="task")
            if iface == "mail.collective.threads.get/1":
                msgs = [_sample_msg(4, thread_id=4), _sample_msg(10, thread_id=4)] if ctx.actor.actor_id == "alpha" else [_sample_msg(4, thread_id=4)]
                return {"thread_id": args["thread_id"], "messages": msgs}
            raise AssertionError(iface)

        def reconcile(self, operation, args, ctx):
            return (False, None)

    policy = FilePolicy(
        actors={
            "contrib.alpha/alice": {
                "projects": {"contrib-alpha": ["read"]},
                "programs": ["port.contributor.catalog"],
            },
            "contrib.beta/bob": {
                "projects": {"contrib-beta": ["read"]},
                "programs": ["port.contributor.catalog"],
            },
            "collective/alpha": {
                "projects": {"collective-mailbox": ["read"]},
                "programs": ["mail.collective.read"],
            },
            "collective/beta": {
                "projects": {"collective-mailbox": ["read"]},
                "programs": ["mail.collective.read"],
            },
        }
    )
    gw = Gateway(
        cat,
        policy,
        MemorySecrets({}),
        {"contrib_port": ContribPortAdapter(), "mail_stub": MailStubAdapter()},
    )

    alice = Actor(actor_id="alice", namespace="contrib.alpha")
    bob = Actor(actor_id="bob", namespace="contrib.beta")

    # PORT-01 r3 through Gateway.execute on contrib-alpha
    out_a = gw.execute(
        alice,
        {
            "program_id": "port.contributor.catalog",
            "arguments": {
                "project_id": "contrib-alpha",
                "namespace": "contrib.alpha",
                "providerBinding": "memory-store:alpha-v1",
                "modelBinding": "synthetic-classifier:alpha-v1",
                "query": "docs",
            },
        },
    )
    assert out_a["state"] == "succeeded"
    assert out_a["result"]["status"] == "ok"
    assert out_a["result"]["portsExercised"] == ["identity", "search", "knowledge", "model", "provider"]
    assert out_a["result"]["principal"] == "contrib.alpha/alice"

    # Cross-namespace isolation: bob cannot run against contrib-alpha
    with pytest.raises(CustodiumError) as exc:
        gw.execute(
            bob,
            {
                "program_id": "port.contributor.catalog",
                "arguments": {
                    "project_id": "contrib-alpha",
                    "namespace": "contrib.alpha",
                    "providerBinding": "memory-store:alpha-v1",
                    "modelBinding": "synthetic-classifier:alpha-v1",
                    "query": "docs",
                },
            },
        )
    assert exc.value.code in ("NOT_FOUND", AUTHZ_DENIED)

    # Same immutable program runs cleanly for bob on contrib-beta
    out_b = gw.execute(
        bob,
        {
            "program_id": "port.contributor.catalog",
            "arguments": {
                "project_id": "contrib-beta",
                "namespace": "contrib.beta",
                "providerBinding": "sqlite-store:beta-v2",
                "modelBinding": "synthetic-classifier:beta-v2",
                "query": "notes",
            },
        },
    )
    assert out_b["state"] == "succeeded"
    assert out_b["result"]["status"] == "ok"
    assert out_b["result"]["principal"] == "contrib.beta/bob"

    # MAIL-01 r1 through Gateway.execute for two distinct principals
    alpha = Actor(actor_id="alpha", namespace="collective")
    beta = Actor(actor_id="beta", namespace="collective")

    # Caller peek override rejected by input schema before any adapter dispatch
    with pytest.raises(CustodiumError) as exc_peek:
        gw.execute(
            alpha,
            {
                "program_id": "mail.collective.read",
                "arguments": {
                    "project_id": "collective-mailbox",
                    "operation": "unread_peek",
                    "limit": 2,
                    "peek": False,
                },
            },
        )
    assert exc_peek.value.code == INVALID_ARGUMENTS
    assert mail_seen == []

    # Distinct principals execute unread_peek and thread with scoped visibility
    m_peek = gw.execute(
        beta,
        {
            "program_id": "mail.collective.read",
            "arguments": {
                "project_id": "collective-mailbox",
                "operation": "unread_peek",
                "channel": "general",
                "limit": 2,
            },
        },
    )
    assert m_peek["state"] == "succeeded"
    assert m_peek["result"]["complete"] is False
    assert m_peek["result"]["continuationSupported"] is False
    assert m_peek["result"]["peekEnforced"] is True

    m_thr_a = gw.execute(
        alpha,
        {
            "program_id": "mail.collective.read",
            "arguments": {"project_id": "collective-mailbox", "operation": "thread", "thread_id": 4},
        },
    )
    m_thr_b = gw.execute(
        beta,
        {
            "program_id": "mail.collective.read",
            "arguments": {"project_id": "collective-mailbox", "operation": "thread", "thread_id": 4},
        },
    )
    assert [m["id"] for m in m_thr_a["result"]["messages"]] == [4, 10]
    assert [m["id"] for m in m_thr_b["result"]["messages"]] == [4]
