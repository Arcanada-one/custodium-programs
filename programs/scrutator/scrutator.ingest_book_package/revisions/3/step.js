// Custodium pure-step/1 program: scrutator.ingest_book_package r3 (QuickJS host ABI)
// Uses scrutator.chunks.list/2 with include_content=false for lightweight readback on oversized books.
// Deterministically ingests a bounded book-package/2 slice (manifest, document slices,
// objects, relations) and verifies readback via scrutator.chunks.list/2 in one governed
// custodium.execute invocation. Zero host callables, zero ambient clock/randomness.

var DEFAULT_PROJECT_ID = "scrutator";
var MAX_PAYLOAD_BYTES = 524288; // 512 KiB hard envelope cap
var MAX_READBACK_CALLS = 10; // 1 ingest + <= 10 readbacks <= 12 max_calls
var SHA256_RE = /^(?:sha256:)?([0-9a-f]{64})$/;
var NAMESPACE_RE = /^[a-z0-9][a-z0-9._-]{0,127}$/;

function isPlainObj(v) {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

function isFlagSet(v) {
  return v !== undefined && v !== null && v !== false;
}

function isNonNegInt(v) {
  return typeof v === "number" && Math.floor(v) === v && v >= 0;
}

function utf8Len(s) {
  var n = 0;
  for (var i = 0; i < s.length; i++) {
    var c = s.charCodeAt(i);
    if (c < 0x80) n += 1;
    else if (c < 0x800) n += 2;
    else if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length) {
      n += 4;
      i++;
    } else n += 3;
  }
  return n;
}

function normalizeSha256(s) {
  if (typeof s !== "string") return null;
  var m = SHA256_RE.exec(s);
  return m ? m[1] : null;
}

function failResult(input, status, reason, partial) {
  var p = isPlainObj(partial) ? partial : {};
  return {
    result: {
      status: status,
      package_id: typeof input.package_id === "string" ? input.package_id : "",
      namespace: typeof input.namespace === "string" ? input.namespace : "",
      chunks_indexed: isNonNegInt(p.chunks_indexed) ? p.chunks_indexed : 0,
      objects_indexed: isNonNegInt(p.objects_indexed) ? p.objects_indexed : 0,
      edges_indexed: isNonNegInt(p.edges_indexed) ? p.edges_indexed : 0,
      unresolved_relations: isNonNegInt(p.unresolved_relations) ? p.unresolved_relations : 0,
      doc_ids: Array.isArray(p.doc_ids) ? p.doc_ids : [],
      verified: false,
      content_hashes: isPlainObj(p.content_hashes) ? p.content_hashes : {},
      verified_paths: Array.isArray(p.verified_paths) ? p.verified_paths : [],
      reason: reason
    }
  };
}

function extractReadbackHash(res) {
  if (Array.isArray(res)) {
    if (res.length > 0 && isPlainObj(res[0])) {
      if (typeof res[0].content_hash === "string" && res[0].content_hash.length > 0) {
        return res[0].content_hash;
      }
      if (isPlainObj(res[0].metadata) && typeof res[0].metadata.content_hash === "string" && res[0].metadata.content_hash.length > 0) {
        return res[0].metadata.content_hash;
      }
    }
    return null;
  }
  if (!isPlainObj(res)) return null;
  if (typeof res.content_hash === "string" && res.content_hash.length > 0) {
    return res.content_hash;
  }
  var list = Array.isArray(res.chunks)
    ? res.chunks
    : Array.isArray(res.items)
      ? res.items
      : null;
  if (list && list.length > 0 && isPlainObj(list[0])) {
    if (typeof list[0].content_hash === "string" && list[0].content_hash.length > 0) {
      return list[0].content_hash;
    }
    if (isPlainObj(list[0].metadata) && typeof list[0].metadata.content_hash === "string" && list[0].metadata.content_hash.length > 0) {
      return list[0].metadata.content_hash;
    }
  }
  return null;
}

function extractChunkCount(res) {
  if (Array.isArray(res)) return res.length;
  if (!isPlainObj(res)) return -1;
  if (isNonNegInt(res.chunk_count)) return res.chunk_count;
  if (isNonNegInt(res.total)) return res.total;
  if (isNonNegInt(res.count)) return res.count;
  if (Array.isArray(res.chunks)) return res.chunks.length;
  if (Array.isArray(res.items)) return res.items.length;
  return -1;
}

function step(input, state) {
  if (!isPlainObj(input)) {
    return failResult({}, "failed", "input must be an object");
  }

  var projectId =
    typeof input.project_id === "string" && input.project_id.length > 0
      ? input.project_id
      : DEFAULT_PROJECT_ID;

  // Round 0: validate namespace, package_id, manifest_sha256, and payload bounds; emit ingest call.
  if (!state || state.round === 0) {
    if (typeof input.namespace !== "string" || !NAMESPACE_RE.test(input.namespace)) {
      return failResult(input, "failed", "invalid namespace");
    }
    if (Array.isArray(input.allowed_namespaces) && input.allowed_namespaces.length > 0) {
      var nsAllowed = false;
      for (var ni = 0; ni < input.allowed_namespaces.length; ni++) {
        if (input.allowed_namespaces[ni] === input.namespace) {
          nsAllowed = true;
          break;
        }
      }
      if (!nsAllowed) {
        return failResult(input, "failed", "namespace not in allowed_namespaces");
      }
    }
    if (typeof input.package_id !== "string" || input.package_id.length === 0 || input.package_id.length > 128) {
      return failResult(input, "failed", "invalid package_id");
    }
    var reqDigest = normalizeSha256(input.manifest_sha256);
    if (!reqDigest) {
      return failResult(input, "failed", "manifest_sha256 must be a valid sha256 hex digest");
    }
    if (!isPlainObj(input.manifest) || input.manifest.schema_version !== "book-package/2") {
      return failResult(input, "failed", "manifest.schema_version must be 'book-package/2'");
    }
    var manifestDigest = normalizeSha256(input.manifest.content_sha256);
    if (!manifestDigest || manifestDigest !== reqDigest) {
      return failResult(input, "failed", "manifest.content_sha256 does not match manifest_sha256");
    }

    var batchIndex = input.batch_index !== undefined ? input.batch_index : 0;
    var batchTotal = input.batch_total !== undefined ? input.batch_total : 1;
    if (!isNonNegInt(batchIndex) || !isNonNegInt(batchTotal) || batchTotal < 1 || batchIndex >= batchTotal) {
      return failResult(input, "failed", "invalid batch_index or batch_total");
    }

    var slices = Array.isArray(input.document_slices) ? input.document_slices : [];
    var objects = Array.isArray(input.objects) ? input.objects : [];
    var relations = Array.isArray(input.relations) ? input.relations : [];
    if (slices.length === 0 && objects.length === 0 && relations.length === 0) {
      return failResult(input, "failed", "at least one of document_slices, objects, or relations is required");
    }

    var sourcePaths = [];
    var seenPaths = {};
    for (var si = 0; si < slices.length; si++) {
      var sl = slices[si];
      if (!isPlainObj(sl) || typeof sl.source_path !== "string" || sl.source_path.length === 0 || typeof sl.content !== "string") {
        return failResult(input, "failed", "malformed document_slices entry");
      }
      if (sl.source_path.indexOf("..") !== -1) {
        return failResult(input, "failed", "source_path must not contain '..'");
      }
      if (!seenPaths[sl.source_path]) {
        seenPaths[sl.source_path] = true;
        sourcePaths.push(sl.source_path);
      }
    }
    sourcePaths.sort();

    var ingestArgs = {
      namespace: input.namespace,
      package_id: input.package_id,
      manifest: input.manifest,
      batch_index: batchIndex,
      batch_total: batchTotal,
      document_slices: slices,
      objects: objects,
      relations: relations
    };
    if (typeof input.project === "string" && input.project.length > 0) {
      ingestArgs.project = input.project;
    }
    if (typeof input.objects_only === "boolean") {
      ingestArgs.objects_only = input.objects_only;
    }

    var maxBytes =
      isNonNegInt(input.max_payload_bytes) && input.max_payload_bytes >= 1024 && input.max_payload_bytes <= MAX_PAYLOAD_BYTES
        ? input.max_payload_bytes
        : MAX_PAYLOAD_BYTES;
    var payloadBytes = utf8Len(JSON.stringify(ingestArgs));
    if (payloadBytes > maxBytes) {
      return failResult(
        input,
        "failed",
        "ingest payload exceeds byte bound (" + payloadBytes + " > " + maxBytes + ")"
      );
    }

    return {
      calls: [
        {
          interface: "scrutator.book_package.ingest/2",
          project_id: projectId,
          args: ingestArgs
        }
      ],
      memo: {
        phase: "ingested",
        project_id: projectId,
        source_paths: sourcePaths
      }
    };
  }

  var memo = isPlainObj(state.memo) ? state.memo : {};

  // Round 1: inspect ingest response and emit lightweight readback scrutator.chunks.list/2 calls (include_content=false).
  if (state.round === 1 && memo.phase === "ingested") {
    var ingestRes = Array.isArray(state.results) ? state.results[0] : null;
    if (!isPlainObj(ingestRes)) {
      return failResult(input, "failed", "malformed ingest response");
    }
    if (isFlagSet(ingestRes.denied) || isFlagSet(ingestRes.revoked)) {
      return failResult(input, "failed", String(ingestRes.reason || "ingest denied"));
    }
    if (isFlagSet(ingestRes.unavailable)) {
      return failResult(input, "failed", String(ingestRes.reason || "scrutator unavailable"));
    }

    var chunksIndexed = isNonNegInt(ingestRes.chunks_indexed) ? ingestRes.chunks_indexed : -1;
    var objectsIndexed = isNonNegInt(ingestRes.objects_indexed) ? ingestRes.objects_indexed : 0;
    var edgesIndexed = isNonNegInt(ingestRes.edges_indexed) ? ingestRes.edges_indexed : 0;
    var unresolved = isNonNegInt(ingestRes.unresolved_relations) ? ingestRes.unresolved_relations : 0;
    if (chunksIndexed < 0) {
      return failResult(input, "failed", "ingest response missing non-negative chunks_indexed");
    }

    var docIds = [];
    if (Array.isArray(ingestRes.doc_ids)) {
      for (var di = 0; di < ingestRes.doc_ids.length; di++) {
        if (typeof ingestRes.doc_ids[di] === "string") {
          docIds.push(ingestRes.doc_ids[di]);
        }
      }
    }

    var contentHashes = {};
    var hashPaths = [];
    if (isPlainObj(ingestRes.content_hashes)) {
      var hKeys = Object.keys(ingestRes.content_hashes).sort();
      for (var hi = 0; hi < hKeys.length; hi++) {
        var hk = hKeys[hi];
        var hv = ingestRes.content_hashes[hk];
        if (typeof hv === "string" && hv.length > 0) {
          contentHashes[hk] = hv;
          hashPaths.push(hk);
        }
      }
    }

    var summary = {
      chunks_indexed: chunksIndexed,
      objects_indexed: objectsIndexed,
      edges_indexed: edgesIndexed,
      unresolved_relations: unresolved,
      doc_ids: docIds,
      content_hashes: contentHashes
    };

    var verifyPaths = [];
    var seenVerify = {};
    var memoPaths = Array.isArray(memo.source_paths) ? memo.source_paths : [];
    for (var mp = 0; mp < memoPaths.length; mp++) {
      if (!seenVerify[memoPaths[mp]]) {
        seenVerify[memoPaths[mp]] = true;
        verifyPaths.push(memoPaths[mp]);
      }
    }
    for (var hp = 0; hp < hashPaths.length; hp++) {
      if (!seenVerify[hashPaths[hp]]) {
        seenVerify[hashPaths[hp]] = true;
        verifyPaths.push(hashPaths[hp]);
      }
    }
    verifyPaths.sort();

    if (input.verify_readback === false) {
      return failResult(input, "unverified", "readback verification disabled by caller", summary);
    }

    if (verifyPaths.length === 0) {
      // Objects/relations-only batch without document_slices: verify by package_id via single chunks.list call.
      return {
        calls: [
          {
            interface: "scrutator.chunks.list/2",
            project_id: memo.project_id || projectId,
            args: {
              namespace: input.namespace,
              package_id: input.package_id,
              include_content: false
            }
          }
        ],
        memo: {
          phase: "verified",
          project_id: memo.project_id || projectId,
          summary: summary,
          verify_paths: [],
          package_only_verify: true
        }
      };
    }

    if (verifyPaths.length > MAX_READBACK_CALLS) {
      verifyPaths = verifyPaths.slice(0, MAX_READBACK_CALLS);
    }

    var calls = [];
    for (var vp = 0; vp < verifyPaths.length; vp++) {
      calls.push({
        interface: "scrutator.chunks.list/2",
        project_id: memo.project_id || projectId,
        args: {
          namespace: input.namespace,
          source_path: verifyPaths[vp],
          include_content: false
        }
      });
    }

    return {
      calls: calls,
      memo: {
        phase: "verified",
        project_id: memo.project_id || projectId,
        summary: summary,
        verify_paths: verifyPaths,
        package_only_verify: false
      }
    };
  }

  // Round 2: verify readback chunk_count > 0 and content_hash match.
  if (state.round === 2 && memo.phase === "verified") {
    var sum = isPlainObj(memo.summary) ? memo.summary : {};
    var results = Array.isArray(state.results) ? state.results : [];
    var verifiedPaths = [];

    if (memo.package_only_verify === true) {
      var pkgRes = results[0];
      if (!Array.isArray(pkgRes) && (!isPlainObj(pkgRes) || isFlagSet(pkgRes.denied) || isFlagSet(pkgRes.unavailable))) {
        return failResult(input, "unverified", "package readback failed or unavailable", sum);
      }
      var pkgCount = extractChunkCount(pkgRes);
      if (pkgCount <= 0 && sum.edges_indexed === 0) {
        return failResult(input, "unverified", "readback returned zero chunks for package", sum);
      }
      return {
        result: {
          status: "ok",
          package_id: input.package_id,
          namespace: input.namespace,
          chunks_indexed: sum.chunks_indexed,
          objects_indexed: sum.objects_indexed,
          edges_indexed: sum.edges_indexed,
          unresolved_relations: sum.unresolved_relations,
          doc_ids: sum.doc_ids,
          verified: true,
          content_hashes: sum.content_hashes,
          verified_paths: verifiedPaths
        }
      };
    }

    var expectedPaths = Array.isArray(memo.verify_paths) ? memo.verify_paths : [];
    if (results.length !== expectedPaths.length) {
      return failResult(input, "unverified", "readback result count mismatch", sum);
    }

    var expectedHashes = isPlainObj(sum.content_hashes) ? sum.content_hashes : {};
    for (var i = 0; i < expectedPaths.length; i++) {
      var path = expectedPaths[i];
      var rb = results[i];
      if (!Array.isArray(rb) && (!isPlainObj(rb) || isFlagSet(rb.denied) || isFlagSet(rb.unavailable))) {
        return failResult(input, "unverified", "readback failed for source_path: " + path, sum);
      }
      var cnt = extractChunkCount(rb);
      if (cnt <= 0) {
        return failResult(input, "unverified", "readback chunk_count is 0 for source_path: " + path, sum);
      }
      if (typeof expectedHashes[path] === "string" && expectedHashes[path].length > 0) {
        var actualHash = extractReadbackHash(rb);
        if (actualHash !== expectedHashes[path]) {
          return failResult(
            input,
            "unverified",
            "readback content_hash mismatch for source_path: " + path,
            sum
          );
        }
      }
      verifiedPaths.push(path);
    }

    return {
      result: {
        status: "ok",
        package_id: input.package_id,
        namespace: input.namespace,
        chunks_indexed: sum.chunks_indexed,
        objects_indexed: sum.objects_indexed,
        edges_indexed: sum.edges_indexed,
        unresolved_relations: sum.unresolved_relations,
        doc_ids: sum.doc_ids,
        verified: true,
        content_hashes: sum.content_hashes,
        verified_paths: verifiedPaths
      }
    };
  }

  return failResult(input, "failed", "unexpected program round or state");
}
