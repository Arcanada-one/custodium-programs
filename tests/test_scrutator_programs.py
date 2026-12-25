"""Behavioral QuickJS and Gateway.execute tests for Scrutator C1.8 programs:
- scrutator.ingest_book_package/1
- scrutator.hybrid_graph_retrieve/1
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
INGEST_PKG = ROOT / "programs/scrutator/scrutator.ingest_book_package/revisions/1"
INGEST_PKG_R2 = ROOT / "programs/scrutator/scrutator.ingest_book_package/revisions/2"
INGEST_PKG_R3 = ROOT / "programs/scrutator/scrutator.ingest_book_package/revisions/3"
INGEST_PKG_R4 = ROOT / "programs/scrutator/scrutator.ingest_book_package/revisions/4"
INGEST_PKG_R5 = ROOT / "programs/scrutator/scrutator.ingest_book_package/revisions/5"
RETRIEVE_PKG = ROOT / "programs/scrutator/scrutator.hybrid_graph_retrieve/revisions/1"
RETRIEVE_PKG_R2 = ROOT / "programs/scrutator/scrutator.hybrid_graph_retrieve/revisions/2"
RETRIEVE_PKG_R3 = ROOT / "programs/scrutator/scrutator.hybrid_graph_retrieve/revisions/3"


def _load_pkg(pkg_dir: Path) -> tuple[dict, str, dict, dict]:
    manifest = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
    source = (pkg_dir / manifest["entrypoint"]).read_text(encoding="utf-8")
    in_schema = json.loads((pkg_dir / manifest["input_schema"]).read_text(encoding="utf-8"))
    out_schema = json.loads((pkg_dir / manifest["output_schema"]).read_text(encoding="utf-8"))
    return manifest, source, in_schema, out_schema


def _assert_schema_valid(schema: dict, instance: Any) -> None:
    sys.path.insert(0, str(ROOT / "tools"))
    import schema_policy

    errs = list(schema_policy.closed_validator(schema).iter_errors(instance))
    assert not errs, [f"{list(e.path)}: {e.message}" for e in errs]


def _run_quickjs(source: str, program_input: dict, handler, max_rounds: int = 6) -> tuple[dict, list[dict]]:
    quickjs = pytest.importorskip("quickjs")
    ctx = quickjs.Context()
    ctx.eval(source)
    state = {"round": 0, "results": [], "memo": None}
    recorded: list[dict] = []
    for _ in range(max_rounds):
        out = json.loads(ctx.eval(f"JSON.stringify(step({json.dumps(program_input)}, {json.dumps(state)}))"))
        if "result" in out:
            return out["result"], recorded
        results = []
        for c in out["calls"]:
            recorded.append(c)
            results.append(handler(c))
        state = {"round": state["round"] + 1, "results": results, "memo": out.get("memo")}
    raise AssertionError("step() exceeded max rounds")


def _sample_ingest_input(**overrides: Any) -> dict:
    digest = "sha256:" + "a" * 64
    base: dict[str, Any] = {
        "namespace": "arcanada-books-kb",
        "package_id": "pkg-book-001",
        "manifest_sha256": digest,
        "manifest": {
            "schema_version": "book-package/2",
            "book_id": "book-001",
            "title": "Systems Foundations",
            "language": "en",
            "content_sha256": digest,
        },
        "batch_index": 0,
        "batch_total": 1,
        "document_slices": [
            {
                "source_path": "books/pkg-book-001/document.md#part-0",
                "content": '<a id="p0001"></a>Chapter 1 content.',
            }
        ],
        "objects": [
            {
                "object_id": "obj-001",
                "object_type": "fact",
                "page": 1,
                "content": "Core fact.",
                "metadata": {},
            }
        ],
        "relations": [
            {
                "source_object_id": "obj-001",
                "target_object_id": "obj-002",
                "relation": "supports",
                "weight": 0.9,
                "page": 1,
            }
        ],
    }
    base.update(overrides)
    return base


# =====================================================================
# scrutator.ingest_book_package/1
# =====================================================================


def test_ingest_book_package_happy_path_and_readback_verification():
    _, source, in_schema, out_schema = _load_pkg(INGEST_PKG)
    inp = _sample_ingest_input()
    _assert_schema_valid(in_schema, inp)

    slice_path = "books/pkg-book-001/document.md#part-0"

    def handler(call: dict) -> dict:
        if call["interface"] == "scrutator.book_package.ingest/1":
            return {
                "package_id": "pkg-book-001",
                "namespace": "arcanada-books-kb",
                "doc_ids": ["doc-001"],
                "content_hashes": {slice_path: "hash-abc-123"},
                "chunks_indexed": 4,
                "objects_indexed": 1,
                "edges_indexed": 1,
                "unresolved_relations": 0,
                "ingest_ms": 42.5,
            }
        if call["interface"] == "scrutator.chunks.list/1":
            assert call["args"] == {"namespace": "arcanada-books-kb", "source_path": slice_path}
            return {
                "chunk_count": 4,
                "chunks": [{"chunk_id": "c1", "content_hash": "hash-abc-123"}],
            }
        raise AssertionError(f"unexpected call {call}")

    res, calls = _run_quickjs(source, inp, handler)
    _assert_schema_valid(out_schema, res)
    assert [c["interface"] for c in calls] == [
        "scrutator.book_package.ingest/1",
        "scrutator.chunks.list/1",
    ]
    assert res["status"] == "ok"
    assert res["verified"] is True
    assert res["chunks_indexed"] == 4
    assert res["objects_indexed"] == 1
    assert res["edges_indexed"] == 1
    assert res["content_hashes"] == {slice_path: "hash-abc-123"}
    assert res["verified_paths"] == [slice_path]


def test_ingest_book_package_top_level_array_readback_and_package_only_verify():
    _, source, in_schema, out_schema = _load_pkg(INGEST_PKG)
    inp = _sample_ingest_input()
    _assert_schema_valid(in_schema, inp)
    slice_path = "books/pkg-book-001/document.md#part-0"

    # 1. Top-level JSON array response from GET /v1/chunks (Scrutator list[ChunkLookupResult])
    def handler_array(call: dict):
        if call["interface"] == "scrutator.book_package.ingest/1":
            return {
                "package_id": "pkg-book-001",
                "namespace": "arcanada-books-kb",
                "doc_ids": ["doc-001"],
                "content_hashes": {slice_path: "sha256:abc123"},
                "chunks_indexed": 2,
                "objects_indexed": 1,
                "edges_indexed": 1,
                "unresolved_relations": 0,
                "ingest_ms": 18.0,
            }
        if call["interface"] == "scrutator.chunks.list/1":
            assert call["args"] == {"namespace": "arcanada-books-kb", "source_path": slice_path}
            return [
                {
                    "chunk_id": "c1",
                    "chunk_index": 0,
                    "source_path": slice_path,
                    "source_type": "md",
                    "content_preview": "Chapter 1",
                    "metadata": {"content_hash": "sha256:abc123", "package_id": "pkg-book-001"},
                },
                {
                    "chunk_id": "c2",
                    "chunk_index": 1,
                    "source_path": slice_path,
                    "source_type": "md",
                    "content_preview": "Chapter 1 cont.",
                    "metadata": {"content_hash": "sha256:abc123", "package_id": "pkg-book-001"},
                },
            ]
        raise AssertionError(f"unexpected call {call}")

    res_arr, _ = _run_quickjs(source, inp, handler_array)
    _assert_schema_valid(out_schema, res_arr)
    assert res_arr["status"] == "ok"
    assert res_arr["verified"] is True
    assert res_arr["verified_paths"] == [slice_path]

    # 2. Objects/relations-only batch (no document_slices) -> verifies by package_id with array response
    pkg_only_inp = _sample_ingest_input(document_slices=[])
    _assert_schema_valid(in_schema, pkg_only_inp)

    def handler_pkg_only(call: dict):
        if call["interface"] == "scrutator.book_package.ingest/1":
            return {
                "package_id": "pkg-book-001",
                "namespace": "arcanada-books-kb",
                "doc_ids": [],
                "content_hashes": {},
                "chunks_indexed": 0,
                "objects_indexed": 1,
                "edges_indexed": 1,
                "unresolved_relations": 0,
                "ingest_ms": 10.0,
            }
        if call["interface"] == "scrutator.chunks.list/1":
            assert call["args"] == {"namespace": "arcanada-books-kb", "package_id": "pkg-book-001"}
            return [
                {
                    "chunk_id": "c-obj-1",
                    "chunk_index": 0,
                    "source_path": "books/pkg-book-001/objects.jsonl",
                    "source_type": "book_object",
                    "metadata": {"package_id": "pkg-book-001"},
                }
            ]
        raise AssertionError(f"unexpected call {call}")

    res_pkg, _ = _run_quickjs(source, pkg_only_inp, handler_pkg_only)
    _assert_schema_valid(out_schema, res_pkg)
    assert res_pkg["status"] == "ok"
    assert res_pkg["verified"] is True
    assert res_pkg["verified_paths"] == []


def test_ingest_book_package_readback_mismatch_and_zero_chunks_unverified():
    _, source, _, out_schema = _load_pkg(INGEST_PKG)
    inp = _sample_ingest_input()
    slice_path = "books/pkg-book-001/document.md#part-0"

    # 1. content_hash mismatch -> unverified
    def handler_mismatch(call: dict) -> dict:
        if call["interface"] == "scrutator.book_package.ingest/1":
            return {
                "doc_ids": ["doc-001"],
                "content_hashes": {slice_path: "hash-expected"},
                "chunks_indexed": 2,
                "objects_indexed": 1,
                "edges_indexed": 0,
                "unresolved_relations": 0,
            }
        return {"chunk_count": 2, "chunks": [{"chunk_id": "c1", "content_hash": "hash-wrong"}]}

    res_bad_hash, _ = _run_quickjs(source, inp, handler_mismatch)
    _assert_schema_valid(out_schema, res_bad_hash)
    assert res_bad_hash["status"] == "unverified"
    assert res_bad_hash["verified"] is False
    assert "content_hash mismatch" in res_bad_hash["reason"]

    # 2. zero chunks on readback -> unverified
    def handler_zero(call: dict) -> dict:
        if call["interface"] == "scrutator.book_package.ingest/1":
            return {
                "doc_ids": ["doc-001"],
                "content_hashes": {slice_path: "hash-expected"},
                "chunks_indexed": 2,
                "objects_indexed": 0,
                "edges_indexed": 0,
                "unresolved_relations": 0,
            }
        return {"chunk_count": 0, "chunks": []}

    res_zero, _ = _run_quickjs(source, inp, handler_zero)
    _assert_schema_valid(out_schema, res_zero)
    assert res_zero["status"] == "unverified"
    assert res_zero["verified"] is False


def test_ingest_book_package_fail_closed_validation_zero_calls():
    _, source, _, out_schema = _load_pkg(INGEST_PKG)

    # 1. manifest_sha256 mismatch
    bad_sha = _sample_ingest_input(manifest_sha256="sha256:" + "b" * 64)
    res_sha, calls_sha = _run_quickjs(source, bad_sha, lambda c: {})
    _assert_schema_valid(out_schema, res_sha)
    assert res_sha["status"] == "failed" and res_sha["verified"] is False
    assert calls_sha == []

    # 2. payload exceeds max_payload_bytes
    big_slice = _sample_ingest_input(
        max_payload_bytes=1024,
        document_slices=[{"source_path": "books/p/doc.md", "content": "x" * 2000}],
    )
    res_big, calls_big = _run_quickjs(source, big_slice, lambda c: {})
    _assert_schema_valid(out_schema, res_big)
    assert res_big["status"] == "failed" and res_big["verified"] is False
    assert calls_big == []

    # 3. disallowed namespace
    bad_ns = _sample_ingest_input(allowed_namespaces=["other-ns"])
    res_ns, calls_ns = _run_quickjs(source, bad_ns, lambda c: {})
    _assert_schema_valid(out_schema, res_ns)
    assert res_ns["status"] == "failed" and calls_ns == []


# =====================================================================
# scrutator.hybrid_graph_retrieve/1
# =====================================================================


def test_hybrid_graph_retrieve_in_db_4way_skips_extra_traverse():
    _, source, in_schema, out_schema = _load_pkg(RETRIEVE_PKG)
    inp = {
        "namespace": "arcanada-books-kb",
        "query": "feedback loops",
        "limit": 5,
        "graph_hops": 1,
        "expand_hops": 2,
        "fetch_neighbors": True,
    }
    _assert_schema_valid(in_schema, inp)

    def handler(call: dict) -> dict:
        assert call["interface"] == "scrutator.search/1"
        return {
            "hits": [
                {
                    "chunk_id": "chk-b",
                    "content": "Beta feedback",
                    "dense_rank": 1,
                    "sparse_rank": 2,
                    "fts_rank": 3,
                    "graph_rank": 1,
                    "graph_hop": 0,
                },
                {
                    "chunk_id": "chk-a",
                    "content": "Alpha feedback",
                    "dense_rank": 1,
                    "sparse_rank": 2,
                    "fts_rank": 3,
                    "graph_rank": 1,
                    "graph_hop": 0,
                },
            ],
            "graph_edges": [{"source_chunk_id": "chk-a", "target_chunk_id": "chk-b", "edge_type": "supports"}],
            "telemetry": {
                "embed_ms": 10.0,
                "dense_ms": 5.0,
                "sparse_ms": 3.0,
                "fts_ms": 2.0,
                "graph_ms": 4.0,
                "rerank_ms": 0.0,
                "total_ms": 24.0,
                "chunks_scanned": 100,
                "returned_tokens": 120,
                "rrf_mode": "4way",
                "rerank_used": False,
            },
        }

    res, calls = _run_quickjs(source, inp, handler)
    _assert_schema_valid(out_schema, res)
    assert len(calls) == 1
    assert res["status"] == "ok"
    # Tied exact RRF score -> deterministic lexicographic chunk_id tie-break: chk-a before chk-b
    assert [h["chunk_id"] for h in res["hits"]] == ["chk-a", "chk-b"]
    expected_score = round(1 / 61 + 1 / 62 + 1 / 63 + 1 / 61, 12)
    assert res["hits"][0]["score"] == expected_score
    assert res["returned_tokens"] == 120


def test_hybrid_graph_retrieve_multi_round_traverse_fetch_and_rrf_fusion():
    _, source, in_schema, out_schema = _load_pkg(RETRIEVE_PKG)
    inp = {
        "namespace": "arcanada-books-kb",
        "query": "resilience",
        "limit": 5,
        "graph_hops": 0,
        "graph_weight": 1.5,
        "filters": {"package_id": "pkg-book-001", "page_min": 1, "page_max": 50},
        "expand_hops": 2,
        "edge_types": ["supports"],
        "fetch_neighbors": True,
        "max_fetch_neighbors": 2,
    }
    _assert_schema_valid(in_schema, inp)

    def handler(call: dict) -> dict:
        if call["interface"] == "scrutator.search/1":
            assert call["args"]["package_id"] == "pkg-book-001"
            assert call["args"]["page_min"] == 1
            assert call["args"]["page_max"] == 50
            assert call["args"]["graph_weight"] == 1.5
            assert "filters" not in call["args"]
            return {
                "hits": [
                    {"chunk_id": "chk-1", "content": "Seed 1", "dense_rank": 1, "sparse_rank": 1, "fts_rank": 2},
                    {"chunk_id": "chk-2", "content": "Seed 2", "dense_rank": 3, "sparse_rank": 4},
                ],
                "telemetry": {
                    "embed_ms": 8.0,
                    "dense_ms": 4.0,
                    "sparse_ms": 2.0,
                    "fts_ms": 1.0,
                    "graph_ms": 0.0,
                    "rerank_ms": 0.0,
                    "total_ms": 15.0,
                    "chunks_scanned": 50,
                    "returned_tokens": 10,
                    "rrf_mode": "3way",
                    "rerank_used": False,
                },
            }
        if call["interface"] == "scrutator.graph.traverse/1":
            assert call["args"]["seed_chunk_ids"] == ["chk-1", "chk-2"]
            assert call["args"]["max_hops"] == 2
            return {
                "namespace": "arcanada-books-kb",
                "neighbor_chunks": [
                    {"chunk_id": "chk-2", "hop_distance": 1, "graph_rank": 1},
                    {"chunk_id": "chk-3", "hop_distance": 1, "graph_rank": 2, "source_path": "books/b/doc.md"},
                    {"chunk_id": "chk-4", "hop_distance": 2, "graph_rank": 3},
                ],
                "entities": [],
                "edges": [
                    {"source_chunk_id": "chk-1", "target_chunk_id": "chk-3", "edge_type": "supports"},
                    {"source_chunk_id": "chk-1", "target_chunk_id": "chk-2", "edge_type": "supports"},
                ],
                "telemetry": {"graph_ms": 6.5},
            }
        if call["interface"] == "scrutator.fetch/1":
            assert call["args"]["by"] == "chunk_id"
            assert call["args"]["include"] == ["content", "provenance"]
            assert set(call["args"].keys()) == {"by", "id", "include"}
            cid = call["args"]["id"]
            return {
                "source_id": "0123456789abcdef",
                "path": f"books/b/{cid}.md",
                "content": f"Fetched body for {cid}",
                "content_len_tokens": 12,
                "content_hash": "sha256:" + "0" * 64,
                "index_snapshot_id": "snap-1",
                "indexed_at": "2026-12-21T00:00:00Z",
                "embedding_model_id": "bge-m3",
                "namespace": "arcanada-books-kb",
                "trust_class": "evidence",
                "citation": {"chunk_id": cid, "page_start": 12, "page_end": 12},
            }
        raise AssertionError(f"unexpected call {call}")

    res1, calls1 = _run_quickjs(source, inp, handler)
    res2, _ = _run_quickjs(source, inp, handler)
    _assert_schema_valid(out_schema, res1)
    # Deterministic byte-identical output
    assert json.dumps(res1, sort_keys=True) == json.dumps(res2, sort_keys=True)
    assert [c["interface"] for c in calls1] == [
        "scrutator.search/1",
        "scrutator.graph.traverse/1",
        "scrutator.fetch/1",
        "scrutator.fetch/1",
    ]
    # chk-2 was in Round 0 so it is NOT refetched; chk-3 and chk-4 ARE fetched
    fetched_ids = [c["args"]["id"] for c in calls1 if c["interface"] == "scrutator.fetch/1"]
    assert fetched_ids == ["chk-3", "chk-4"]
    by_id = {h["chunk_id"]: h for h in res1["hits"]}
    assert by_id["chk-3"]["content"] == "Fetched body for chk-3"
    assert by_id["chk-3"]["source_path"] == "books/b/chk-3.md"
    assert by_id["chk-3"]["citation"]["page_start"] == 12
    assert res1["telemetry"]["rrf_mode"] == "4way"
    assert res1["telemetry"]["graph_ms"] == 6.5
    assert len(res1["graph_edges"]) == 2
    assert res1["returned_tokens"] > 0


# =====================================================================
# Full Custodium Gateway.execute integration + authz denial
# =====================================================================


def test_scrutator_programs_execute_through_custodium_gateway_with_authz(tmp_path):
    pytest.importorskip("custodium")
    from custodium.catalog import Catalog
    from custodium.errors import AUTHZ_DENIED, NOT_FOUND, CustodiumError
    from custodium.gateway import Gateway
    from custodium.ports import Actor, FilePolicy, MemorySecrets

    cat = Catalog(tmp_path / "scrutator-progs.db")
    open_obj = {"type": "object"}

    interfaces = [
        ("scrutator.search/1", "read", "read_only"),
        ("scrutator.graph.traverse/1", "read", "read_only"),
        ("scrutator.fetch/1", "read", "read_only"),
        ("scrutator.chunks.list/1", "read", "read_only"),
        ("scrutator.book_package.ingest/1", "write_reversible", "target_key"),
    ]
    for iid, risk, idem in interfaces:
        cat.register_interface({
            "interface_id": iid,
            "risk_class": risk,
            "idempotency": idem,
            "input_schema": open_obj,
            "output_schema": open_obj,
        })

    ops = []
    for iid, risk, idem in interfaces:
        op_name = iid.split("/")[0].replace("scrutator.", "")
        ops.append({
            "operation_id": op_name,
            "version": "1",
            "doc": {"title": f"Scrutator {op_name}", "purpose": f"Synthetic {iid}"},
            "exec": {
                "implements": iid,
                "risk_class": risk,
                "idempotency": idem,
                "input_schema": open_obj,
                "output_schema": open_obj,
                "adapter": {"kind": "scrutator_stub", "config": {"iface": iid}},
            },
        })

    cat.register_project({
        "namespace": "arcanada",
        "project_id": "scrutator",
        "title": "Scrutator",
        "purpose": "Synthetic Scrutator fixture",
        "operations": ops,
    })

    for pkg_dir in (INGEST_PKG, RETRIEVE_PKG):
        m_raw, src, in_s, out_s = _load_pkg(pkg_dir)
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

    calls_seen: list[str] = []

    class ScrutatorStubAdapter:
        def invoke(self, operation, args, ctx):
            iface = operation["exec"]["adapter"]["config"]["iface"]
            calls_seen.append(iface)
            if iface == "scrutator.book_package.ingest/1":
                return {
                    "doc_ids": ["doc-gw-1"],
                    "content_hashes": {"books/pkg-book-001/document.md#part-0": "gw-hash-1"},
                    "chunks_indexed": 3,
                    "objects_indexed": 1,
                    "edges_indexed": 1,
                    "unresolved_relations": 0,
                }
            if iface == "scrutator.chunks.list/1":
                return {"chunk_count": 3, "chunks": [{"chunk_id": "c1", "content_hash": "gw-hash-1"}]}
            if iface == "scrutator.search/1":
                return {
                    "hits": [{"chunk_id": "chk-gw-1", "content": "Gateway result", "dense_rank": 1}],
                    "telemetry": {"rrf_mode": "4way", "graph_ms": 2.0, "returned_tokens": 5},
                }
            return {}

        def reconcile(self, operation, args, ctx):
            return (False, None)

    policy = FilePolicy(
        actors={
            "arcanada/reader": {
                "projects": {"scrutator": ["read"]},
                "programs": ["scrutator.hybrid_graph_retrieve", "scrutator.ingest_book_package"],
            },
            "arcanada/feeder": {
                "projects": {"scrutator": ["read", "write_reversible"]},
                "programs": ["scrutator.ingest_book_package", "scrutator.hybrid_graph_retrieve"],
            },
        }
    )
    gw = Gateway(cat, policy, MemorySecrets({}), {"scrutator_stub": ScrutatorStubAdapter()})
    reader = Actor(actor_id="reader", namespace="arcanada")
    feeder = Actor(actor_id="feeder", namespace="arcanada")

    # 1. Reader succeeds on hybrid_graph_retrieve
    out_r = gw.execute(
        reader,
        {
            "program_id": "scrutator.hybrid_graph_retrieve",
            "arguments": {"namespace": "arcanada-books-kb", "query": "gateway test"},
        },
    )
    assert out_r["state"] == "succeeded"
    assert out_r["result"]["status"] == "ok"
    assert out_r["result"]["hits"][0]["chunk_id"] == "chk-gw-1"

    # 2. Reader is denied fail-closed on ingest_book_package (write_reversible) with 0 ingest calls
    before_calls = len(calls_seen)
    with pytest.raises(CustodiumError) as exc_denied:
        gw.execute(
            reader,
            {
                "program_id": "scrutator.ingest_book_package",
                "arguments": _sample_ingest_input(),
            },
        )
    assert exc_denied.value.code in (AUTHZ_DENIED, NOT_FOUND)
    assert len(calls_seen) == before_calls

    # 3. Feeder succeeds on ingest_book_package with verified readback
    out_f = gw.execute(
        feeder,
        {
            "program_id": "scrutator.ingest_book_package",
            "arguments": _sample_ingest_input(),
        },
    )
    assert out_f["state"] == "succeeded"
    assert out_f["result"]["status"] == "ok"
    assert out_f["result"]["verified"] is True
    assert out_f["result"]["chunks_indexed"] == 3


# =====================================================================
# KC2 s4 revisions/2 behavioral tests
# =====================================================================


def test_ingest_book_package_r2_forwards_kc2_provenance_rights_and_objects_only():
    manifest, source, in_schema, out_schema = _load_pkg(INGEST_PKG_R2)
    assert manifest["revision"] == "2"

    digest = "sha256:" + "a" * 64
    byte_digest = "sha256:" + "b" * 64
    sem_digest = "sha256:" + "c" * 64
    inp = {
        "namespace": "arcanada-books-kb",
        "package_id": "pkg-kc2-001",
        "manifest_sha256": digest,
        "manifest": {
            "schema_version": "book-package/2",
            "book_id": "book-kc2-001",
            "title": "KC2 Provenance Book",
            "language": "en",
            "content_sha256": digest,
            "repository": "Arcanada-one/books-corpus",
            "source_commit": "deadbeef1234",
            "relative_path": "books/kc2-001/manifest.json",
            "revision_id": "rev-2",
            "byte_digest": byte_digest,
            "semantic_content_digest": sem_digest,
            "generation_id": "gen-2026-12-21",
            "kc2_admission": {"status": "admitted", "gate": "kc2-v2"},
            "semantics_status": "verified",
            "extraction_status": "complete",
            "quality_status": "clean",
            "damage_place_count": 0,
            "package_status": "ready",
            "rights_license_class": "restricted_verbatim",
            "publishable_layers": ["objects", "relations"],
            "integrity_status": "verified",
            "objects_only": True,
        },
        "objects_only": True,
        "batch_index": 0,
        "batch_total": 1,
        "document_slices": [],
        "objects": [
            {
                "object_id": "obj-kc2-1",
                "object_type": "claim",
                "page": 3,
                "content": "Bounded KC2 claim.",
                "origin": "extracted",
                "presented_as_author": True,
                "status": "active",
                "qualifiers": {"confidence": "high"},
                "conditions": ["steady_state"],
                "facets": ["governance"],
            }
        ],
        "relations": [
            {
                "source_object_id": "obj-kc2-1",
                "target_object_id": "obj-kc2-2",
                "relation": "supports",
                "weight": 0.95,
                "page": 3,
                "origin": "extracted",
                "presented_as_author": False,
                "status": "active",
                "qualifiers": ["direct"],
                "conditions": {"scope": "ch1"},
                "facets": ["causal"],
            }
        ],
    }
    _assert_schema_valid(in_schema, inp)

    seen_ingest_args: list[dict] = []

    def handler(call: dict):
        if call["interface"] == "scrutator.book_package.ingest/2":
            seen_ingest_args.append(call["args"])
            return {
                "package_id": "pkg-kc2-001",
                "namespace": "arcanada-books-kb",
                "doc_ids": [],
                "content_hashes": {},
                "chunks_indexed": 0,
                "objects_indexed": 1,
                "edges_indexed": 1,
                "unresolved_relations": 0,
                "ingest_ms": 11.2,
            }
        if call["interface"] == "scrutator.chunks.list/1":
            return [{"chunk_id": "c-obj-kc2", "source_path": "books/pkg-kc2-001/objects.jsonl"}]
        raise AssertionError(f"unexpected call {call}")

    res, _ = _run_quickjs(source, inp, handler)
    _assert_schema_valid(out_schema, res)
    assert res["status"] == "ok"
    assert res["verified"] is True
    assert len(seen_ingest_args) == 1
    fwd = seen_ingest_args[0]
    assert fwd["objects_only"] is True
    assert fwd["manifest"]["repository"] == "Arcanada-one/books-corpus"
    assert fwd["manifest"]["rights_license_class"] == "restricted_verbatim"
    assert fwd["manifest"]["damage_place_count"] == 0
    assert fwd["manifest"]["publishable_layers"] == ["objects", "relations"]
    assert fwd["objects"][0]["presented_as_author"] is True
    assert fwd["objects"][0]["qualifiers"] == {"confidence": "high"}
    assert fwd["relations"][0]["origin"] == "extracted"
    assert fwd["relations"][0]["facets"] == ["causal"]


def test_hybrid_graph_retrieve_r2_forwards_kc2_filters():
    manifest, source, in_schema, out_schema = _load_pkg(RETRIEVE_PKG_R2)
    assert manifest["revision"] == "2"

    inp = {
        "namespace": "arcanada-books-kb",
        "query": "kc2 rights filter",
        "include_damaged": False,
        "exclude_restricted_verbatim": True,
    }
    _assert_schema_valid(in_schema, inp)

    seen_search_args: list[dict] = []

    def handler(call: dict) -> dict:
        assert call["interface"] == "scrutator.search/2"
        seen_search_args.append(call["args"])
        return {
            "hits": [{"chunk_id": "chk-kc2-1", "content": "Clean hit", "dense_rank": 1}],
            "telemetry": {"rrf_mode": "3way", "returned_tokens": 4},
        }

    res, calls = _run_quickjs(source, inp, handler)
    _assert_schema_valid(out_schema, res)
    assert len(calls) == 1
    assert seen_search_args[0]["include_damaged"] is False
    assert seen_search_args[0]["exclude_restricted_verbatim"] is True
    assert res["status"] == "ok"


# =====================================================================
# CUST-RETR-BUDGET-01: scrutator.hybrid_graph_retrieve/3 bounded context
# =====================================================================


def test_hybrid_graph_retrieve_r3_budgets_24k_tokens_and_preserves_kc2_fields():
    manifest, source, in_schema, out_schema = _load_pkg(RETRIEVE_PKG_R3)
    assert manifest["revision"] == "3"

    inp = {
        "namespace": "arcanada-books-kb",
        "query": "bounded context retrieval budget",
        "limit": 30,
        "include_damaged": False,
        "exclude_restricted_verbatim": True,
    }
    _assert_schema_valid(in_schema, inp)

    # 24 hits x ~4,000 chars each (~24,000+ content tokens) plus verbose boilerplate metadata
    # and overlapping (package_id, page_start, page_end) duplicates.
    long_body = ("Systems resilience depends on bounded feedback loops and verified provenance. " * 60).strip()
    assert len(long_body) > 4000

    raw_hits = []
    for idx in range(1, 25):
        # Hit 2 intentionally overlaps Hit 1 on (pkg-book-001, page 10..12) with lower score
        if idx == 2:
            pkg_id, p_start, p_end = "pkg-book-001", 11, 13
        else:
            pkg_id, p_start, p_end = f"pkg-book-{idx:03d}", idx * 10, idx * 10 + 2
        raw_hits.append(
            {
                "chunk_id": f"chk-budget-{idx:02d}",
                "content": f"Chunk {idx} intro. " + long_body,
                "source_path": f"books/{pkg_id}/document.md#part-{idx}",
                "dense_rank": idx,
                "sparse_rank": idx,
                "fts_rank": idx,
                "graph_rank": idx,
                "graph_hop": 0,
                "citation": {
                    "chunk_id": f"chk-budget-{idx:02d}",
                    "doc_id": f"doc-{idx:02d}",
                    "source_path": f"books/{pkg_id}/document.md#part-{idx}",
                    "page_start": p_start,
                    "page_end": p_end,
                    "package_id": pkg_id,
                    "object_id": f"obj-{idx:02d}",
                    "graph_hop": 0,
                    "verbose_citation_dump": "X" * 500,
                },
                "metadata": {
                    "package_id": pkg_id,
                    "object_id": f"obj-{idx:02d}",
                    "page_start": p_start,
                    "page_end": p_end,
                    "source_type": "book_object",
                    "quality_status": "clean",
                    "rights_license_class": "restricted_verbatim",
                    "kc2_admission": {"status": "admitted", "gate": "kc2-v2"},
                    "dedup_key": f"dk-{idx:02d}",
                    "graph_neighbors": [f"chk-nbr-{idx:02d}"],
                    "raw_html": "<div>" + ("boilerplate " * 100) + "</div>",
                    "debug_trace": {"huge": "Y" * 1000},
                },
            }
        )

    raw_edges = [
        {"source_chunk_id": f"chk-budget-{i:02d}", "target_chunk_id": f"chk-nbr-{i:02d}", "edge_type": "supports"}
        for i in range(1, 25)
    ]
    telemetry = {
        "embed_ms": 12.0,
        "dense_ms": 5.0,
        "sparse_ms": 3.0,
        "fts_ms": 2.0,
        "graph_ms": 4.0,
        "rerank_ms": 0.0,
        "total_ms": 26.0,
        "chunks_scanned": 240,
        "returned_tokens": 24375,
        "rrf_mode": "4way",
        "rerank_used": False,
    }

    def handler(call: dict) -> dict:
        assert call["interface"] == "scrutator.search/2"
        return {"hits": raw_hits, "graph_edges": raw_edges, "telemetry": telemetry}

    res1, calls = _run_quickjs(source, inp, handler)
    res2, _ = _run_quickjs(source, inp, handler)
    _assert_schema_valid(out_schema, res1)
    assert json.dumps(res1, sort_keys=True) == json.dumps(res2, sort_keys=True)
    assert len(calls) == 1
    assert res1["status"] == "ok"
    assert res1["max_context_tokens"] == 3500
    assert res1["budget_truncated"] is True
    assert 0 < res1["returned_tokens"] <= 3500
    assert res1["telemetry"] == telemetry

    # Overlapping hit chk-budget-02 (pkg-book-001, pages 11..13) must be deduplicated against chk-budget-01 (10..12)
    returned_ids = [h["chunk_id"] for h in res1["hits"]]
    assert "chk-budget-01" in returned_ids
    assert "chk-budget-02" not in returned_ids
    assert len(res1["hits"]) < 24

    for h in res1["hits"]:
        assert len(h["content"]) <= 1200
        assert h["content"].endswith("…")
        # Required KC2 / citation / graph fields ALWAYS preserved
        assert h["chunk_id"].startswith("chk-budget-")
        assert h["package_id"].startswith("pkg-book-")
        assert h["object_id"].startswith("obj-")
        assert isinstance(h["page_start"], int)
        assert isinstance(h["page_end"], int)
        assert h["source_type"] == "book_object"
        assert h["quality_status"] == "clean"
        assert h["rights_license_class"] == "restricted_verbatim"
        assert h["kc2_admission"] == {"status": "admitted", "gate": "kc2-v2"}
        assert h["dedup_key"].startswith("dk-")
        assert h["score"] > 0
        assert isinstance(h["graph_neighbors"], list) and len(h["graph_neighbors"]) == 1
        # Verbose boilerplate stripped in compact_mode=True
        assert "raw_html" not in h.get("metadata", {})
        assert "debug_trace" not in h.get("metadata", {})
        assert "verbose_citation_dump" not in h.get("citation", {})


def test_hybrid_graph_retrieve_r3_non_compact_and_untruncated_small_input():
    _, source, in_schema, out_schema = _load_pkg(RETRIEVE_PKG_R3)

    # 1. Small input fits easily -> budget_truncated=False, no ellipsis
    small_inp = {
        "namespace": "arcanada-books-kb",
        "query": "short answer",
        "max_context_tokens": 2000,
        "max_chunk_chars": 500,
        "compact_mode": True,
    }
    _assert_schema_valid(in_schema, small_inp)

    def small_handler(call: dict) -> dict:
        return {
            "hits": [
                {
                    "chunk_id": "chk-small-1",
                    "content": "Concise verified fact.",
                    "dense_rank": 1,
                    "metadata": {"package_id": "pkg-s", "page_start": 1, "page_end": 1},
                }
            ],
            "telemetry": {"rrf_mode": "4way", "graph_ms": 1.0},
        }

    res_small, _ = _run_quickjs(source, small_inp, small_handler)
    _assert_schema_valid(out_schema, res_small)
    assert res_small["status"] == "ok"
    assert res_small["budget_truncated"] is False
    assert res_small["max_context_tokens"] == 2000
    assert res_small["returned_tokens"] < 200
    assert res_small["hits"][0]["content"] == "Concise verified fact."

    # 2. compact_mode=False keeps overlapping pages and extra metadata while still enforcing max_chunk_chars
    non_compact_inp = {
        "namespace": "arcanada-books-kb",
        "query": "overlap keep",
        "max_context_tokens": 4000,
        "max_chunk_chars": 150,
        "compact_mode": False,
    }
    _assert_schema_valid(in_schema, non_compact_inp)

    def overlap_handler(call: dict) -> dict:
        return {
            "hits": [
                {
                    "chunk_id": "chk-ov-1",
                    "content": "word " * 60,
                    "dense_rank": 1,
                    "metadata": {"package_id": "pkg-1", "page_start": 5, "page_end": 6, "raw_html": "<p>keep</p>"},
                },
                {
                    "chunk_id": "chk-ov-2",
                    "content": "word " * 60,
                    "dense_rank": 2,
                    "metadata": {"package_id": "pkg-1", "page_start": 5, "page_end": 6, "raw_html": "<p>keep2</p>"},
                },
            ],
            "telemetry": {"rrf_mode": "4way", "graph_ms": 1.0},
        }

    res_nc, _ = _run_quickjs(source, non_compact_inp, overlap_handler)
    _assert_schema_valid(out_schema, res_nc)
    assert [h["chunk_id"] for h in res_nc["hits"]] == ["chk-ov-1", "chk-ov-2"]
    assert res_nc["hits"][0]["metadata"]["raw_html"] == "<p>keep</p>"
    assert len(res_nc["hits"][0]["content"]) <= 150
    assert res_nc["hits"][0]["content"].endswith("…")


# =====================================================================
# scrutator.ingest_book_package/3 (include_content=false readback)
# =====================================================================


def test_ingest_book_package_r3_uses_chunks_list_v2_include_content_false():
    manifest, source, in_schema, out_schema = _load_pkg(INGEST_PKG_R3)
    assert manifest["revision"] == "3"
    dep_refs = {d["ref"] for d in manifest["dependencies"]}
    assert dep_refs == {"scrutator.book_package.ingest/2", "scrutator.chunks.list/2"}
    assert len(manifest["purpose"]) <= 280

    inp = _sample_ingest_input()
    _assert_schema_valid(in_schema, inp)
    slice_path = "books/pkg-book-001/document.md#part-0"

    def handler(call: dict) -> Any:
        if call["interface"] == "scrutator.book_package.ingest/2":
            return {
                "package_id": "pkg-book-001",
                "namespace": "arcanada-books-kb",
                "doc_ids": ["doc-001"],
                "content_hashes": {slice_path: "hash-r3-123"},
                "chunks_indexed": 1200,
                "objects_indexed": 1,
                "edges_indexed": 1,
                "unresolved_relations": 0,
                "ingest_ms": 42.0,
            }
        if call["interface"] == "scrutator.chunks.list/2":
            assert call["args"]["include_content"] is False
            assert call["args"]["source_path"] == slice_path
            assert call["args"]["namespace"] == "arcanada-books-kb"
            return [
                {
                    "chunk_id": "chk-001",
                    "chunk_index": 0,
                    "source_path": slice_path,
                    "content_preview": "",
                    "metadata": {"content_hash": "hash-r3-123"},
                }
            ]
        raise AssertionError(f"Unexpected interface call: {call}")

    res, recorded = _run_quickjs(source, inp, handler)
    _assert_schema_valid(out_schema, res)
    assert res["status"] == "ok"
    assert res["verified"] is True
    assert res["verified_paths"] == [slice_path]
    assert [c["interface"] for c in recorded] == [
        "scrutator.book_package.ingest/2",
        "scrutator.chunks.list/2",
    ]


def test_ingest_book_package_r3_objects_only_package_readback_include_content_false():
    _, source, in_schema, out_schema = _load_pkg(INGEST_PKG_R3)
    inp = _sample_ingest_input(document_slices=[], objects_only=True)
    _assert_schema_valid(in_schema, inp)

    def handler(call: dict) -> Any:
        if call["interface"] == "scrutator.book_package.ingest/2":
            assert call["args"]["objects_only"] is True
            return {
                "package_id": "pkg-book-001",
                "namespace": "arcanada-books-kb",
                "doc_ids": [],
                "content_hashes": {},
                "chunks_indexed": 0,
                "objects_indexed": 1,
                "edges_indexed": 1,
                "unresolved_relations": 0,
                "ingest_ms": 11.5,
            }
        if call["interface"] == "scrutator.chunks.list/2":
            assert call["args"] == {
                "namespace": "arcanada-books-kb",
                "package_id": "pkg-book-001",
                "include_content": False,
            }
            return [
                {
                    "chunk_id": "chk-obj-1",
                    "chunk_index": 0,
                    "content_preview": "",
                    "metadata": {"package_id": "pkg-book-001"},
                }
            ]
        raise AssertionError(f"Unexpected interface call: {call}")

    res, recorded = _run_quickjs(source, inp, handler)
    _assert_schema_valid(out_schema, res)
    assert res["status"] == "ok"
    assert res["verified"] is True
    assert [c["interface"] for c in recorded] == [
        "scrutator.book_package.ingest/2",
        "scrutator.chunks.list/2",
    ]


# =====================================================================
# scrutator.ingest_book_package/4 (chunks.list/3 + include_metadata=false + pagination)
# =====================================================================


def test_ingest_book_package_r4_paginates_chunks_list_v3_compact():
    manifest, source, in_schema, out_schema = _load_pkg(INGEST_PKG_R4)
    assert manifest["revision"] == "4"
    dep_refs = {d["ref"] for d in manifest["dependencies"]}
    assert dep_refs == {"scrutator.book_package.ingest/2", "scrutator.chunks.list/3"}
    assert len(manifest["purpose"]) <= 280

    inp = _sample_ingest_input()
    _assert_schema_valid(in_schema, inp)
    slice_path = "books/pkg-book-001/document.md#part-0"

    def handler(call: dict) -> Any:
        if call["interface"] == "scrutator.book_package.ingest/2":
            return {
                "package_id": "pkg-book-001",
                "namespace": "arcanada-books-kb",
                "doc_ids": ["doc-001"],
                "content_hashes": {slice_path: "hash-r4-giant"},
                "chunks_indexed": 4350,
                "objects_indexed": 1,
                "edges_indexed": 1,
                "unresolved_relations": 0,
                "ingest_ms": 88.0,
            }
        if call["interface"] == "scrutator.chunks.list/3":
            assert call["args"]["include_content"] is False
            assert call["args"]["include_metadata"] is False
            assert call["args"]["limit"] == 2000
            assert call["args"]["source_path"] == slice_path
            assert call["args"]["namespace"] == "arcanada-books-kb"
            off = call["args"]["offset"]
            if off == 0:
                return {
                    "chunk_count": 2000,
                    "chunks": [
                        {
                            "chunk_id": "chk-0",
                            "chunk_index": 0,
                            "source_path": slice_path,
                            "content_preview": "",
                            "content_hash": "hash-r4-giant",
                            "metadata": {},
                        }
                    ],
                }
            if off == 2000:
                return {"chunk_count": 2000, "chunks": []}
            if off == 4000:
                return {"chunk_count": 350, "chunks": []}
            raise AssertionError(f"Unexpected offset: {off}")
        raise AssertionError(f"Unexpected interface call: {call}")

    res, recorded = _run_quickjs(source, inp, handler, max_rounds=8)
    _assert_schema_valid(out_schema, res)
    assert res["status"] == "ok"
    assert res["verified"] is True
    assert res["verified_paths"] == [slice_path]
    assert [c["interface"] for c in recorded] == [
        "scrutator.book_package.ingest/2",
        "scrutator.chunks.list/3",
        "scrutator.chunks.list/3",
        "scrutator.chunks.list/3",
    ]
    assert [c["args"]["offset"] for c in recorded[1:]] == [0, 2000, 4000]


def test_ingest_book_package_r4_objects_only_package_readback_compact():
    _, source, in_schema, out_schema = _load_pkg(INGEST_PKG_R4)
    inp = _sample_ingest_input(document_slices=[], objects_only=True)
    _assert_schema_valid(in_schema, inp)

    def handler(call: dict) -> Any:
        if call["interface"] == "scrutator.book_package.ingest/2":
            assert call["args"]["objects_only"] is True
            return {
                "package_id": "pkg-book-001",
                "namespace": "arcanada-books-kb",
                "doc_ids": [],
                "content_hashes": {},
                "chunks_indexed": 0,
                "objects_indexed": 1,
                "edges_indexed": 1,
                "unresolved_relations": 0,
                "ingest_ms": 11.5,
            }
        if call["interface"] == "scrutator.chunks.list/3":
            assert call["args"] == {
                "namespace": "arcanada-books-kb",
                "package_id": "pkg-book-001",
                "include_content": False,
                "include_metadata": False,
                "limit": 2000,
                "offset": 0,
            }
            return [
                {
                    "chunk_id": "chk-obj-1",
                    "chunk_index": 0,
                    "content_preview": "",
                    "content_hash": "hash-obj-1",
                    "metadata": {},
                }
            ]
        raise AssertionError(f"Unexpected interface call: {call}")

    res, recorded = _run_quickjs(source, inp, handler)
    _assert_schema_valid(out_schema, res)
    assert res["status"] == "ok"
    assert res["verified"] is True
    assert [c["interface"] for c in recorded] == [
        "scrutator.book_package.ingest/2",
        "scrutator.chunks.list/3",
    ]



# =====================================================================
# scrutator.ingest_book_package/5
# =====================================================================


def _first_ingest_call(pkg_dir: Path, inp: dict) -> tuple[dict, list[dict]]:
    """Run until the ingest call is answered "unavailable": the program ends after that one call."""
    _, source, _, _ = _load_pkg(pkg_dir)
    return _run_quickjs(source, inp, lambda call: {"unavailable": True})


def test_r5_forwards_chunker_count_and_supplier_unchanged():
    extra = {"chunker": "book-count1:abc", "expected_chunks": 0, "supplier": "Example Supplier"}
    inp = _sample_ingest_input(**extra)
    _assert_schema_valid(_load_pkg(INGEST_PKG_R5)[2], inp)
    _, calls = _first_ingest_call(INGEST_PKG_R5, inp)
    assert calls[0]["interface"] == "scrutator.book_package.ingest/3"
    assert {k: calls[0]["args"][k] for k in extra} == extra


def test_r5_without_the_new_fields_sends_the_same_request_as_r4():
    inp = _sample_ingest_input()
    old = _first_ingest_call(INGEST_PKG_R4, inp)[1]
    new = _first_ingest_call(INGEST_PKG_R5, inp)[1]
    assert new[0]["args"] == old[0]["args"]


@pytest.mark.parametrize(
    "extra",
    [
        {"chunker": "book-count1:abc"},
        {"expected_chunks": 3},
        {"supplier": "x\n"},
        {"supplier": "x\u0085y"},
        {"supplier": "x" * 129},
        {"supplier": ""},
    ],
)
def test_r5_refuses_before_any_call(extra):
    inp = _sample_ingest_input(**extra)
    assert _schema_errors(INGEST_PKG_R5, inp)
    res, calls = _first_ingest_call(INGEST_PKG_R5, inp)
    assert (res["status"], calls) == ("failed", [])


@pytest.mark.parametrize("key", ["verified_caller", "ingest_call_key", "supplier_stated_by_sender"])
def test_r5_refuses_reserved_names_in_object_metadata(key):
    inp = _sample_ingest_input()
    inp["objects"][0]["metadata"] = {key: "forged"}
    assert _schema_errors(INGEST_PKG_R5, inp)
    res, calls = _first_ingest_call(INGEST_PKG_R5, inp)
    assert (res["status"], calls) == ("failed", [])


@pytest.mark.parametrize("key", ["verified_caller", "ingest_call_key"])
def test_r5_input_is_closed_to_caller_fields(key):
    """A guard, not a new behaviour: r4 refuses unknown names too."""
    assert _schema_errors(INGEST_PKG_R5, _sample_ingest_input(**{key: "forged"}))


def _schema_errors(pkg_dir: Path, instance: dict) -> list:
    sys.path.insert(0, str(ROOT / "tools"))
    import schema_policy

    return list(schema_policy.closed_validator(_load_pkg(pkg_dir)[2]).iter_errors(instance))


def _loader_shaped_input() -> dict:
    """The fields the book loader sends beyond the r4 schema, with made-up values."""
    inp = _sample_ingest_input()
    generation = {"run_id": "run-1", "tool": "t", "tool_version": "1"}
    inp["manifest"].update(dict.fromkeys(("repository", "source_commit", "relative_path", "revision_id",
                                          "semantic_content_digest", "generation_id")))
    inp["objects"][0].update(page_end=2, text_language="eng", generation=generation, kc2_admission="not_measured",
                             semantic_facets={"aboutness": {}}, origin=None, facets=None)
    inp["relations"][0].update(relation_id="rel-1", generation=generation, kc2_admission="not_measured",
                               properties={"note": "x"})
    return inp


def test_r5_accepts_and_forwards_the_loaders_row_fields_and_null_provenance():
    inp = _loader_shaped_input()
    assert not _schema_errors(INGEST_PKG_R5, inp)
    _, calls = _first_ingest_call(INGEST_PKG_R5, inp)
    for key in ("manifest", "objects", "relations"):
        assert calls[0]["args"][key] == inp[key]


def test_r5_still_refuses_unknown_row_fields():
    for coll in ("objects", "relations"):
        inp = _loader_shaped_input()
        inp[coll][0]["another_field"] = 1
        assert _schema_errors(INGEST_PKG_R5, inp)


@pytest.mark.parametrize("key", ["verified_caller", "ingest_call_key", "supplier_stated_by_sender"])
def test_r5_refuses_reserved_names_in_relation_properties(key):
    inp = _loader_shaped_input()
    inp["relations"][0]["properties"] = {key: "forged"}
    assert _schema_errors(INGEST_PKG_R5, inp)
    res, calls = _first_ingest_call(INGEST_PKG_R5, inp)
    assert (res["status"], calls) == ("failed", [])
    assert "relations[].properties" in res["reason"]
