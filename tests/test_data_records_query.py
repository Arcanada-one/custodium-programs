"""Behavioral QuickJS and real Gateway.execute + SqlReadAdapter tests for data.records.query/1 (DATA-01)."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
DATA_R1 = ROOT / "programs/data/data.records.query/revisions/1"


def _load_data_r1() -> tuple[dict, str, dict, dict]:
    manifest = json.loads((DATA_R1 / "manifest.json").read_text(encoding="utf-8"))
    source = (DATA_R1 / manifest["entrypoint"]).read_text(encoding="utf-8")
    in_schema = json.loads((DATA_R1 / manifest["input_schema"]).read_text(encoding="utf-8"))
    out_schema = json.loads((DATA_R1 / manifest["output_schema"]).read_text(encoding="utf-8"))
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


def _sample_host_response(
    *,
    query_name: str,
    query_kind: str,
    rows: list[dict[str, Any]],
    columns: list[str],
    limit: int = 10,
    offset: int = 0,
    has_more: bool = False,
    next_offset: int | None = None,
    next_cursor: str | None = None,
    read_only_enforced: bool = True,
) -> dict[str, Any]:
    return {
        "rows": rows,
        "columns": columns,
        "pagination": {
            "limit": limit,
            "offset": offset,
            "returned_rows": len(rows),
            "has_more": has_more,
            "next_offset": next_offset,
            "next_cursor": next_cursor,
        },
        "snapshot": {
            "source_id": "commerce_ro",
            "schema_version": "1",
            "snapshot_id": "commerce_ro:v1:abcdef0123456789",
            "snapshot_digest": "abcdef0123456789" * 4,
            "sqlite_schema_version": 3,
            "sqlite_data_version": 1,
            "read_only": read_only_enforced,
        },
        "contract": {
            "contract_schema": "custodium.sql-read-result/1",
            "query_name": query_name,
            "query_kind": query_kind,
            "query_contract_digest": "11" * 32,
            "source_id": "commerce_ro",
            "source_contract_digest": "22" * 32,
            "allowed_columns": columns,
            "projected_columns": columns,
            "join_semantics": (
                {
                    "join_type": "LEFT JOIN",
                    "null_semantics": "unmatched_right_rows_preserved_as_null",
                    "duplicate_key_semantics": "multiplicity_preserved_ordered_and_bounded",
                }
                if query_kind == "join"
                else None
            ),
            "limits": {
                "max_rows": 50,
                "max_bytes": 16384,
                "max_time_ms": 1000,
                "max_join_cardinality": 10 if query_kind == "join" else None,
            },
        },
        "release_receipt": {
            "receipt_schema": "custodium.sql-release-receipt/1",
            "invocation_id": "inv-0001",
            "call_key": "inv-0001:0:0",
            "principal": "demo/reader",
            "tenant_scope_digest": "33" * 32,
            "query_name": query_name,
            "query_contract_digest": "11" * 32,
            "source_contract_digest": "22" * 32,
            "snapshot_digest": "abcdef0123456789" * 4,
            "result_digest": "44" * 32,
            "row_count": len(rows),
            "payload_bytes": 128,
            "read_only_enforced": read_only_enforced,
        },
    }


def test_data_r1_select_and_join_preserve_nulls_multiplicity_and_cursor():
    _, source, in_schema, out_schema = _load_data_r1()

    # 1. Parameterized SELECT with column subset
    sel_inp = {
        "project_id": "commerce-sql",
        "mode": "select",
        "query_name": "list_orders",
        "params": {"status": "open", "min_amount_cents": 1000},
        "columns": ["order_id", "amount_cents"],
        "limit": 5,
    }
    _assert_schema_valid(in_schema, sel_inp)
    sel_rows = [{"order_id": "ord-1", "amount_cents": 1500}, {"order_id": "ord-2", "amount_cents": 3200}]
    sel_res, sel_calls = _run_quickjs(
        source,
        sel_inp,
        lambda c: _sample_host_response(
            query_name="list_orders",
            query_kind="select",
            rows=sel_rows,
            columns=["order_id", "amount_cents"],
            limit=5,
        ),
    )
    _assert_schema_valid(out_schema, sel_res)
    assert len(sel_calls) == 1
    assert sel_calls[0]["interface"] == "db.records.select/1"
    assert sel_calls[0]["project_id"] == "commerce-sql"
    assert sel_calls[0]["args"] == {
        "status": "open",
        "min_amount_cents": 1000,
        "query_name": "list_orders",
        "columns": ["order_id", "amount_cents"],
        "limit": 5,
    }
    assert sel_res["status"] == "ok"
    assert sel_res["rows"] == sel_rows

    # 2. Bounded LEFT JOIN preserving literal NULL row + ordered duplicate-key multiplicity + cursor
    join_inp = {
        "project_id": "commerce-sql",
        "mode": "join",
        "query_name": "orders_with_shipments",
        "params": {"status": "open"},
        "limit": 4,
    }
    _assert_schema_valid(in_schema, join_inp)
    join_rows = [
        {"order_id": "ord-2", "shipment_id": "ship-2a", "carrier": "ups"},
        {"order_id": "ord-2", "shipment_id": "ship-2b", "carrier": "ups"},
        {"order_id": "ord-2", "shipment_id": "ship-2c", "carrier": "fedex"},
        {"order_id": "ord-3", "shipment_id": None, "carrier": None},
    ]
    join_res, join_calls = _run_quickjs(
        source,
        join_inp,
        lambda c: _sample_host_response(
            query_name="orders_with_shipments",
            query_kind="join",
            rows=join_rows,
            columns=["order_id", "shipment_id", "carrier"],
            limit=4,
            has_more=True,
            next_offset=4,
            next_cursor="opaque-cursor-page-2",
        ),
    )
    _assert_schema_valid(out_schema, join_res)
    assert len(join_calls) == 1
    assert join_calls[0]["interface"] == "db.records.join/1"
    assert join_calls[0]["project_id"] == "commerce-sql"
    assert join_res["status"] == "ok"
    assert join_res["rows"] == join_rows
    assert join_res["rows"][3]["shipment_id"] is None and join_res["rows"][3]["carrier"] is None
    assert [r["shipment_id"] for r in join_res["rows"][:3]] == ["ship-2a", "ship-2b", "ship-2c"]
    assert join_res["pagination"]["has_more"] is True
    assert join_res["pagination"]["next_cursor"] == "opaque-cursor-page-2"
    assert join_res["release_receipt"]["read_only_enforced"] is True


def test_data_r1_defense_in_depth_rejects_forbidden_params_and_unverified_host_responses():
    _, source, _, out_schema = _load_data_r1()

    # Forbidden SQL / DSN / identity / control keys inside params -> zero calls
    for bad_key in ("sql", "raw_sql", "where", "dsn", "db_path", "tenant_id", "__tenant_id", "query_name", "limit"):
        res, calls = _run_quickjs(
            source,
            {
                "project_id": "commerce-sql",
                "mode": "select",
                "query_name": "list_orders",
                "params": {bad_key: "x"},
            },
            lambda c: pytest.fail("should never dispatch on forbidden params"),
        )
        _assert_schema_valid(out_schema, res)
        assert calls == []
        assert res["status"] == "invalid_arguments"

    # Mutually exclusive offset + cursor -> zero calls
    res_both, calls_both = _run_quickjs(
        source,
        {
            "project_id": "commerce-sql",
            "mode": "select",
            "query_name": "list_orders",
            "offset": 0,
            "cursor": "abc",
        },
        lambda c: pytest.fail("should never dispatch on offset+cursor"),
    )
    _assert_schema_valid(out_schema, res_both)
    assert calls_both == []
    assert res_both["status"] == "invalid_arguments"

    # Host response without read_only_enforced=True -> failed
    res_not_ro, _ = _run_quickjs(
        source,
        {"project_id": "commerce-sql", "mode": "select", "query_name": "list_orders"},
        lambda c: _sample_host_response(
            query_name="list_orders",
            query_kind="select",
            rows=[],
            columns=["order_id"],
            read_only_enforced=False,
        ),
    )
    _assert_schema_valid(out_schema, res_not_ro)
    assert res_not_ro["status"] == "failed"

    # Host response query_kind mismatch (select returned for join request) -> failed
    res_mismatch, _ = _run_quickjs(
        source,
        {"project_id": "commerce-sql", "mode": "join", "query_name": "orders_with_shipments"},
        lambda c: _sample_host_response(
            query_name="orders_with_shipments",
            query_kind="select",
            rows=[],
            columns=["order_id"],
        ),
    )
    _assert_schema_valid(out_schema, res_mismatch)
    assert res_mismatch["status"] == "failed"

    # Denied & unavailable signals from host -> preserved fail-closed
    res_den, _ = _run_quickjs(
        source,
        {"project_id": "commerce-sql", "mode": "select", "query_name": "list_orders"},
        lambda c: {"denied": True, "reason": "missing scope"},
    )
    _assert_schema_valid(out_schema, res_den)
    assert res_den["status"] == "denied"

    res_unav, _ = _run_quickjs(
        source,
        {"project_id": "commerce-sql", "mode": "select", "query_name": "list_orders"},
        lambda c: {"unavailable": True, "reason": "source offline"},
    )
    _assert_schema_valid(out_schema, res_unav)
    assert res_unav["status"] == "unavailable"


def test_data_r1_executes_through_custodium_gateway_and_sql_read_adapter(tmp_path: Path):
    custodium = pytest.importorskip("custodium")
    from custodium.adapters_sql import (
        DEFAULT_READ_SCOPE,
        SqlQuerySpec,
        SqlReadAdapter,
        SqlSourceSpec,
        sql_result_output_schema,
    )
    from custodium.auth_arcana_port import AuthArcanaAuthPort
    from custodium.catalog import Catalog
    from custodium.errors import AUTHZ_DENIED, INVALID_ARGUMENTS, CustodiumError
    from custodium.gateway import Gateway
    from custodium.ports import FilePolicy, MemorySecrets

    assert custodium.TOOL_NAMES == ("custodium.search", "custodium.describe", "custodium.execute")

    # Build two-tenant synthetic SQLite fixture (NULL join row, duplicate-key rows, colliding order_id)
    db_path = tmp_path / "commerce.sqlite3"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE orders (
                order_id TEXT NOT NULL,
                tenant_id TEXT NOT NULL,
                status TEXT NOT NULL,
                amount_cents INTEGER NOT NULL,
                secret_notes TEXT NOT NULL,
                PRIMARY KEY (tenant_id, order_id)
            );
            CREATE TABLE shipments (
                shipment_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                order_id TEXT NOT NULL,
                carrier TEXT
            );
            """
        )
        conn.executemany(
            "INSERT INTO orders VALUES (?, ?, ?, ?, ?)",
            [
                ("ord-a-01", "tenant-alpha", "open", 1500, "alpha-secret-1"),
                ("ord-a-02", "tenant-alpha", "open", 3200, "alpha-secret-2"),
                ("ord-a-03", "tenant-alpha", "open", 900, "alpha-secret-3"),
                ("ord-a-04", "tenant-alpha", "closed", 2100, "alpha-secret-4"),
                ("ord-a-01", "tenant-beta", "open", 99999, "beta-secret-collide"),
            ],
        )
        conn.executemany(
            "INSERT INTO shipments VALUES (?, ?, ?, ?)",
            [
                ("ship-a-01", "tenant-alpha", "ord-a-01", "dhl"),
                ("ship-a-02a", "tenant-alpha", "ord-a-02", "ups"),
                ("ship-a-02b", "tenant-alpha", "ord-a-02", "fedex"),
                ("ship-b-collide", "tenant-beta", "ord-a-01", "beta-carrier"),
            ],
        )
        conn.commit()
    finally:
        conn.close()

    source = SqlSourceSpec(source_id="commerce_ro", db_path=db_path, schema_version="1")
    queries = {
        "list_orders": SqlQuerySpec(
            query_name="list_orders",
            source_id="commerce_ro",
            kind="select",
            sql=(
                "SELECT o.order_id, o.status, o.amount_cents "
                "FROM orders AS o "
                "WHERE o.tenant_id = :__tenant_id "
                "AND (:status IS NULL OR o.status = :status) "
                "AND (:min_amount_cents IS NULL OR o.amount_cents >= :min_amount_cents) "
                "ORDER BY o.order_id ASC"
            ),
            allowed_columns=("order_id", "status", "amount_cents"),
            restricted_columns=("secret_notes", "tenant_id"),
            allowed_params={"status": "str_or_none", "min_amount_cents": "int_or_none"},
            max_rows=50,
            default_limit=10,
            max_bytes=16384,
            max_time_ms=1000,
        ),
        "orders_with_shipments": SqlQuerySpec(
            query_name="orders_with_shipments",
            source_id="commerce_ro",
            kind="join",
            sql=(
                "SELECT o.order_id, o.status, s.shipment_id, s.carrier "
                "FROM orders AS o "
                "LEFT JOIN shipments AS s "
                "ON s.order_id = o.order_id AND s.tenant_id = o.tenant_id "
                "WHERE o.tenant_id = :__tenant_id "
                "AND (:status IS NULL OR o.status = :status) "
                "ORDER BY o.order_id ASC, s.shipment_id ASC"
            ),
            allowed_columns=("order_id", "status", "shipment_id", "carrier"),
            restricted_columns=("secret_notes", "tenant_id"),
            allowed_params={"status": "str_or_none"},
            join_semantics={
                "join_type": "LEFT JOIN",
                "key_columns": ["tenant_id", "order_id"],
                "null_semantics": "unmatched_right_rows_preserved_as_null",
                "duplicate_key_semantics": "multiplicity_preserved_ordered_and_bounded",
            },
            max_rows=50,
            default_limit=10,
            max_bytes=16384,
            max_time_ms=1000,
            max_join_cardinality=10,
        ),
    }
    adapter = SqlReadAdapter(sources={"commerce_ro": source}, queries=queries)

    cat = Catalog(tmp_path / "catalog.db")
    open_in = {"type": "object", "additionalProperties": True}
    out_s = sql_result_output_schema()
    for iface_id in ("db.records.select/1", "db.records.join/1"):
        cat.register_interface(
            {
                "interface_id": iface_id,
                "risk_class": "read",
                "idempotency": "read_only",
                "input_schema": open_in,
                "output_schema": out_s,
            }
        )
    cat.register_project(
        {
            "namespace": "demo",
            "project_id": "commerce-sql",
            "title": "Commerce SQL",
            "purpose": "Read-only SQL fixture for data.records.query/1",
            "operations": [
                {
                    "operation_id": "records_select",
                    "version": "1",
                    "doc": {"title": "Named SQL SELECT", "purpose": "Allowlisted SELECT"},
                    "exec": {
                        "implements": "db.records.select/1",
                        "risk_class": "read",
                        "idempotency": "read_only",
                        "input_schema": open_in,
                        "output_schema": out_s,
                        "adapter": {
                            "kind": "sql_read",
                            "config": {
                                "source_id": "commerce_ro",
                                "allowed_queries": ["list_orders"],
                                "required_scope": DEFAULT_READ_SCOPE,
                            },
                        },
                    },
                },
                {
                    "operation_id": "records_join",
                    "version": "1",
                    "doc": {"title": "Bounded SQL JOIN", "purpose": "Allowlisted LEFT JOIN"},
                    "exec": {
                        "implements": "db.records.join/1",
                        "risk_class": "read",
                        "idempotency": "read_only",
                        "input_schema": open_in,
                        "output_schema": out_s,
                        "adapter": {
                            "kind": "sql_read",
                            "config": {
                                "source_id": "commerce_ro",
                                "allowed_queries": ["orders_with_shipments"],
                                "required_scope": DEFAULT_READ_SCOPE,
                            },
                        },
                    },
                },
            ],
        }
    )

    m_raw, src, prog_in, prog_out = _load_data_r1()
    cat.register_program(
        {
            "program_id": m_raw["program_id"],
            "revision": m_raw["revision"],
            "title": m_raw["title"],
            "purpose": m_raw["purpose"],
            "requires": [d["ref"] for d in m_raw["dependencies"]],
            "max_risk_class": m_raw["effects"]["max_risk_class"],
            "limits": m_raw["budgets"],
            "input_schema": prog_in,
            "output_schema": prog_out,
        },
        src,
    )

    auth = AuthArcanaAuthPort(default_namespace="demo")
    auth.register_binding(
        "tok-alpha",
        actor_id="alpha",
        namespace="demo",
        scopes=[DEFAULT_READ_SCOPE],
        attributes={"tenant_id": "tenant-alpha"},
    )
    auth.register_binding(
        "tok-beta",
        actor_id="beta",
        namespace="demo",
        scopes=[DEFAULT_READ_SCOPE],
        attributes={"tenant_id": "tenant-beta"},
    )
    policy = auth.wrap_policy(
        FilePolicy(
            {
                "demo/alpha": {"projects": {"commerce-sql": ["read"]}, "programs": ["data.records.query"]},
                "demo/beta": {"projects": {"commerce-sql": ["read"]}, "programs": ["data.records.query"]},
            }
        )
    )
    gw = Gateway(cat, policy, MemorySecrets({}), {"sql_read": adapter})

    alpha = auth.authenticate("tok-alpha")
    beta = auth.authenticate("tok-beta")
    assert alpha is not None and beta is not None

    # 1. Two distinct SELECT parameter sets
    r1 = gw.execute(
        alpha,
        {
            "program_id": "data.records.query",
            "arguments": {
                "project_id": "commerce-sql",
                "mode": "select",
                "query_name": "list_orders",
                "params": {"status": "open", "min_amount_cents": 1000},
            },
        },
    )["result"]
    assert r1["status"] == "ok"
    assert r1["rows"] == [
        {"order_id": "ord-a-01", "status": "open", "amount_cents": 1500},
        {"order_id": "ord-a-02", "status": "open", "amount_cents": 3200},
    ]

    r2 = gw.execute(
        alpha,
        {
            "program_id": "data.records.query",
            "arguments": {
                "project_id": "commerce-sql",
                "mode": "select",
                "query_name": "list_orders",
                "params": {"status": "closed"},
                "columns": ["order_id", "amount_cents"],
            },
        },
    )["result"]
    assert r2["status"] == "ok"
    assert r2["rows"] == [{"order_id": "ord-a-04", "amount_cents": 2100}]

    # 2. Bounded LEFT JOIN with NULL row (ord-a-03), duplicate-key multiplicity (ord-a-02), and cursor pagination
    p1 = gw.execute(
        alpha,
        {
            "program_id": "data.records.query",
            "arguments": {
                "project_id": "commerce-sql",
                "mode": "join",
                "query_name": "orders_with_shipments",
                "params": {"status": "open"},
                "limit": 2,
            },
        },
    )["result"]
    assert p1["status"] == "ok"
    assert p1["pagination"]["has_more"] is True
    p2 = gw.execute(
        alpha,
        {
            "program_id": "data.records.query",
            "arguments": {
                "project_id": "commerce-sql",
                "mode": "join",
                "query_name": "orders_with_shipments",
                "params": {"status": "open"},
                "limit": 2,
                "cursor": p1["pagination"]["next_cursor"],
            },
        },
    )["result"]
    assert p2["status"] == "ok"
    assert p2["pagination"]["has_more"] is False
    all_join = p1["rows"] + p2["rows"]
    assert all_join == [
        {"order_id": "ord-a-01", "status": "open", "shipment_id": "ship-a-01", "carrier": "dhl"},
        {"order_id": "ord-a-02", "status": "open", "shipment_id": "ship-a-02a", "carrier": "ups"},
        {"order_id": "ord-a-02", "status": "open", "shipment_id": "ship-a-02b", "carrier": "fedex"},
        {"order_id": "ord-a-03", "status": "open", "shipment_id": None, "carrier": None},
    ]

    # 3. Two-tenant isolation on colliding order_id 'ord-a-01'
    beta_join = gw.execute(
        beta,
        {
            "program_id": "data.records.query",
            "arguments": {
                "project_id": "commerce-sql",
                "mode": "join",
                "query_name": "orders_with_shipments",
                "params": {"status": "open"},
            },
        },
    )["result"]
    assert beta_join["rows"] == [
        {"order_id": "ord-a-01", "status": "open", "shipment_id": "ship-b-collide", "carrier": "beta-carrier"}
    ]
    assert "alpha-secret" not in json.dumps(beta_join)

    # 4. Forbidden caller SQL/DSN/tenant override & restricted column -> zero DB execution
    adapter.reset_db_executions()
    with pytest.raises(CustodiumError) as exc_sql:
        gw.execute(
            alpha,
            {
                "program_id": "data.records.query",
                "arguments": {
                    "project_id": "commerce-sql",
                    "mode": "select",
                    "query_name": "list_orders",
                    "sql": "SELECT * FROM orders",
                },
            },
        )
    assert exc_sql.value.code == INVALID_ARGUMENTS

    res_param_override = gw.execute(
        alpha,
        {
            "program_id": "data.records.query",
            "arguments": {
                "project_id": "commerce-sql",
                "mode": "select",
                "query_name": "list_orders",
                "params": {"tenant_id": "tenant-beta"},
            },
        },
    )["result"]
    assert res_param_override["status"] == "invalid_arguments"

    with pytest.raises(CustodiumError) as exc_col:
        gw.execute(
            alpha,
            {
                "program_id": "data.records.query",
                "arguments": {
                    "project_id": "commerce-sql",
                    "mode": "select",
                    "query_name": "list_orders",
                    "columns": ["order_id", "secret_notes"],
                },
            },
        )
    assert exc_col.value.code == AUTHZ_DENIED
    assert adapter.db_executions == 0

    # 5. Revoked principal immediately denied with zero DB execution
    auth.revoke("demo/alpha")
    with pytest.raises(CustodiumError) as exc_rev:
        gw.execute(
            alpha,
            {
                "program_id": "data.records.query",
                "arguments": {
                    "project_id": "commerce-sql",
                    "mode": "select",
                    "query_name": "list_orders",
                },
            },
        )
    assert exc_rev.value.code in ("NOT_FOUND", AUTHZ_DENIED)
    assert adapter.db_executions == 0
