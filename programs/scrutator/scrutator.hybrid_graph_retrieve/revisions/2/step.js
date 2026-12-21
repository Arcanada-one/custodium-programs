// Custodium pure-step/1 program: scrutator.hybrid_graph_retrieve r2 (QuickJS host ABI)
// Adds optional include_damaged and exclude_restricted_verbatim search filters.
// Single-call hybrid vector + sparse + FTS + bounded 1-2 hop graph retrieval + optional
// bounded neighbor fetch with deterministic 4-way RRF (k=60) fusion, deduplicated by
// chunk_id and sorted by (-score, chunk_id). Zero LLM reranker side-effects, zero host callables.

var DEFAULT_PROJECT_ID = "scrutator";
var RRF_K = 60;
var MAX_FETCH_CALLS = 6; // 1 search + 1 traverse + <= 6 fetches <= 8 max_calls
var MAX_OUTPUT_BYTES = 1048576; // 1 MiB
var NAMESPACE_RE = /^[a-z0-9][a-z0-9._-]{0,127}$/;

function isPlainObj(v) {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

function isFlagSet(v) {
  return v !== undefined && v !== null && v !== false;
}

function isPosInt(v) {
  return typeof v === "number" && Math.floor(v) === v && v >= 1;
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

function errResult(status, reason) {
  return {
    result: {
      status: status,
      hits: [],
      graph_edges: [],
      telemetry: null,
      returned_tokens: 0,
      reason: reason
    }
  };
}

function extractChunkId(item) {
  if (!isPlainObj(item)) return null;
  if (typeof item.chunk_id === "string" && item.chunk_id.length > 0) return item.chunk_id;
  if (typeof item.id === "string" && item.id.length > 0) return item.id;
  if (isPlainObj(item.citation) && typeof item.citation.chunk_id === "string" && item.citation.chunk_id.length > 0) {
    return item.citation.chunk_id;
  }
  return null;
}

function extractHitsArray(res) {
  if (!isPlainObj(res)) return null;
  if (Array.isArray(res.hits)) return res.hits;
  if (Array.isArray(res.results)) return res.results;
  if (Array.isArray(res.chunks)) return res.chunks;
  return null;
}

function normalizeHit(raw, fallbackRank, graphHopDefault) {
  var cid = extractChunkId(raw);
  if (!cid) return null;
  var out = {
    chunk_id: cid,
    content: typeof raw.content === "string" ? raw.content : (typeof raw.text === "string" ? raw.text : ""),
    source_path: typeof raw.source_path === "string" ? raw.source_path : null,
    citation: isPlainObj(raw.citation) ? raw.citation : null,
    metadata: isPlainObj(raw.metadata) ? raw.metadata : null,
    dense_rank: isPosInt(raw.dense_rank) ? raw.dense_rank : null,
    sparse_rank: isPosInt(raw.sparse_rank) ? raw.sparse_rank : null,
    fts_rank: isPosInt(raw.fts_rank) ? raw.fts_rank : null,
    graph_rank: isPosInt(raw.graph_rank) ? raw.graph_rank : null,
    search_rank: isPosInt(fallbackRank) ? fallbackRank : null,
    graph_hop: isNonNegInt(raw.graph_hop)
      ? raw.graph_hop
      : isNonNegInt(raw.hop_distance)
        ? raw.hop_distance
        : graphHopDefault
  };
  if (out.source_path === null && out.citation && typeof out.citation.source_path === "string") {
    out.source_path = out.citation.source_path;
  }
  return out;
}

function computeRrfScore(entry) {
  var score = 0;
  var hasArm = false;
  if (isPosInt(entry.dense_rank)) {
    score += 1.0 / (RRF_K + entry.dense_rank);
    hasArm = true;
  }
  if (isPosInt(entry.sparse_rank)) {
    score += 1.0 / (RRF_K + entry.sparse_rank);
    hasArm = true;
  }
  if (isPosInt(entry.fts_rank)) {
    score += 1.0 / (RRF_K + entry.fts_rank);
    hasArm = true;
  }
  if (!hasArm && isPosInt(entry.search_rank)) {
    score += 1.0 / (RRF_K + entry.search_rank);
  }
  if (isPosInt(entry.graph_rank)) {
    score += 1.0 / (RRF_K + entry.graph_rank);
  }
  // Round to 12 decimal places for deterministic cross-runtime representation.
  return Math.round(score * 1e12) / 1e12;
}

function estimateTokens(hits) {
  var total = 0;
  for (var i = 0; i < hits.length; i++) {
    var txt = hits[i].content;
    if (typeof txt === "string" && txt.length > 0) {
      total += Math.ceil(utf8Len(txt) / 4);
    }
  }
  return total;
}

function dedupeEdges(edges) {
  var out = [];
  var seen = {};
  for (var i = 0; i < edges.length; i++) {
    var e = edges[i];
    if (!isPlainObj(e)) continue;
    var src = typeof e.source_chunk_id === "string" ? e.source_chunk_id : String(e.source || "");
    var tgt = typeof e.target_chunk_id === "string" ? e.target_chunk_id : String(e.target || "");
    var rel = typeof e.edge_type === "string" ? e.edge_type : String(e.relation || "");
    var key = src + "|" + rel + "|" + tgt;
    if (!seen[key]) {
      seen[key] = true;
      out.push(e);
    }
  }
  out.sort(function (a, b) {
    var ka =
      (a.source_chunk_id || a.source || "") +
      "|" +
      (a.edge_type || a.relation || "") +
      "|" +
      (a.target_chunk_id || a.target || "");
    var kb =
      (b.source_chunk_id || b.source || "") +
      "|" +
      (b.edge_type || b.relation || "") +
      "|" +
      (b.target_chunk_id || b.target || "");
    return ka < kb ? -1 : ka > kb ? 1 : 0;
  });
  return out;
}

function finalizeResult(searchHits, neighborHits, fetchedMap, graphEdges, telemetry, limit, usedTraverse) {
  var byId = {};
  var orderKeys = [];

  for (var i = 0; i < searchHits.length; i++) {
    var sh = searchHits[i];
    if (!byId[sh.chunk_id]) {
      byId[sh.chunk_id] = {
        chunk_id: sh.chunk_id,
        content: sh.content,
        source_path: sh.source_path,
        citation: sh.citation,
        metadata: sh.metadata,
        dense_rank: sh.dense_rank,
        sparse_rank: sh.sparse_rank,
        fts_rank: sh.fts_rank,
        graph_rank: sh.graph_rank,
        search_rank: sh.search_rank,
        graph_hop: sh.graph_hop
      };
      orderKeys.push(sh.chunk_id);
    }
  }

  for (var j = 0; j < neighborHits.length; j++) {
    var nh = neighborHits[j];
    var gRank = isPosInt(nh.graph_rank) ? nh.graph_rank : j + 1;
    var existing = byId[nh.chunk_id];
    var fetched = fetchedMap && fetchedMap[nh.chunk_id] ? fetchedMap[nh.chunk_id] : null;
    if (existing) {
      if (existing.graph_rank === null || gRank < existing.graph_rank) {
        existing.graph_rank = gRank;
      }
      if (existing.graph_hop === null || (nh.graph_hop !== null && nh.graph_hop < existing.graph_hop)) {
        existing.graph_hop = nh.graph_hop;
      }
    } else {
      var content = nh.content;
      var citation = nh.citation;
      var sourcePath = nh.source_path;
      var metadata = nh.metadata;
      if (fetched) {
        if (typeof fetched.content === "string" && fetched.content.length > 0) content = fetched.content;
        if (isPlainObj(fetched.citation)) citation = fetched.citation;
        if (typeof fetched.source_path === "string" && fetched.source_path.length > 0) {
          sourcePath = fetched.source_path;
        } else if (typeof fetched.path === "string" && fetched.path.length > 0) {
          sourcePath = fetched.path;
        }
        if (isPlainObj(fetched.metadata)) metadata = fetched.metadata;
      }
      byId[nh.chunk_id] = {
        chunk_id: nh.chunk_id,
        content: content,
        source_path: sourcePath,
        citation: citation,
        metadata: metadata,
        dense_rank: null,
        sparse_rank: null,
        fts_rank: null,
        graph_rank: gRank,
        search_rank: null,
        graph_hop: nh.graph_hop
      };
      orderKeys.push(nh.chunk_id);
    }
  }

  var fused = [];
  for (var k = 0; k < orderKeys.length; k++) {
    var entry = byId[orderKeys[k]];
    var score = computeRrfScore(entry);
    var hitObj = {
      chunk_id: entry.chunk_id,
      score: score,
      content: entry.content
    };
    if (entry.source_path !== null) hitObj.source_path = entry.source_path;
    if (entry.citation !== null) hitObj.citation = entry.citation;
    if (entry.metadata !== null) hitObj.metadata = entry.metadata;
    if (entry.graph_hop !== null) hitObj.graph_hop = entry.graph_hop;
    fused.push(hitObj);
  }

  // Deterministic sort: (-score, chunk_id)
  fused.sort(function (a, b) {
    if (a.score !== b.score) return b.score - a.score;
    return a.chunk_id < b.chunk_id ? -1 : a.chunk_id > b.chunk_id ? 1 : 0;
  });

  if (fused.length > limit) {
    fused = fused.slice(0, limit);
  }

  var edgesOut = dedupeEdges(graphEdges || []);
  var telOut = isPlainObj(telemetry) ? telemetry : null;
  if (telOut && usedTraverse) {
    telOut = Object.assign({}, telOut, { rrf_mode: "4way" });
  }

  var returnedTokens =
    !usedTraverse && telOut && isNonNegInt(telOut.returned_tokens)
      ? telOut.returned_tokens
      : estimateTokens(fused);

  var out = {
    status: "ok",
    hits: fused,
    graph_edges: edgesOut,
    telemetry: telOut,
    returned_tokens: returnedTokens
  };

  while (out.hits.length > 1 && utf8Len(JSON.stringify(out)) > MAX_OUTPUT_BYTES) {
    out.hits.pop();
    out.returned_tokens = estimateTokens(out.hits);
  }

  return { result: out };
}

function step(input, state) {
  if (!isPlainObj(input)) {
    return errResult("failed", "input must be an object");
  }

  var projectId =
    typeof input.project_id === "string" && input.project_id.length > 0
      ? input.project_id
      : DEFAULT_PROJECT_ID;
  var limit = isPosInt(input.limit) && input.limit <= 50 ? input.limit : 10;
  var graphHops = isNonNegInt(input.graph_hops) && input.graph_hops <= 2 ? input.graph_hops : 1;
  var expandHops = isNonNegInt(input.expand_hops) && input.expand_hops <= 2 ? input.expand_hops : 0;
  var seedLimit = isPosInt(input.seed_limit) && input.seed_limit <= 20 ? input.seed_limit : 5;
  var traverseLimit = isPosInt(input.traverse_limit) && input.traverse_limit <= 200 ? input.traverse_limit : 32;
  var maxFetch =
    isPosInt(input.max_fetch_neighbors) && input.max_fetch_neighbors <= MAX_FETCH_CALLS
      ? input.max_fetch_neighbors
      : 4;

  // Round 0: validate inputs and emit scrutator.search/2.
  if (!state || state.round === 0) {
    if (typeof input.query !== "string" || input.query.trim().length === 0) {
      return errResult("failed", "query must be a non-empty string");
    }
    if (typeof input.namespace !== "string" || !NAMESPACE_RE.test(input.namespace)) {
      return errResult("failed", "invalid namespace");
    }
    if (isPlainObj(input.filters)) {
      var f = input.filters;
      if (isPosInt(f.page_min) && isPosInt(f.page_max) && f.page_min > f.page_max) {
        return errResult("failed", "filters.page_min cannot exceed filters.page_max");
      }
    }

    var searchArgs = {
      query: input.query,
      namespace: input.namespace,
      limit: limit,
      graph_hops: graphHops,
      include_telemetry: input.include_telemetry !== false
    };
    if (input.use_sparse !== undefined) {
      searchArgs.use_sparse = Boolean(input.use_sparse);
    }
    if (isPlainObj(input.filters)) {
      var flt = input.filters;
      if (typeof flt.project === "string" && flt.project.length > 0) searchArgs.project = flt.project;
      if (typeof flt.source_type === "string" && flt.source_type.length > 0) searchArgs.source_type = flt.source_type;
      if (typeof flt.package_id === "string" && flt.package_id.length > 0) searchArgs.package_id = flt.package_id;
      if (typeof flt.book_id === "string" && flt.book_id.length > 0) searchArgs.book_id = flt.book_id;
      if (Array.isArray(flt.object_types) && flt.object_types.length > 0) searchArgs.object_types = flt.object_types;
      if (isPosInt(flt.page_min)) searchArgs.page_min = flt.page_min;
      if (isPosInt(flt.page_max)) searchArgs.page_max = flt.page_max;
    }
    if (Array.isArray(input.edge_types) && input.edge_types.length > 0) {
      searchArgs.graph_edge_types = input.edge_types;
    }
    if (typeof input.graph_weight === "number" && input.graph_weight >= 0 && input.graph_weight <= 10) {
      searchArgs.graph_weight = input.graph_weight;
    }
    if (typeof input.include_damaged === "boolean") {
      searchArgs.include_damaged = input.include_damaged;
    }
    if (typeof input.exclude_restricted_verbatim === "boolean") {
      searchArgs.exclude_restricted_verbatim = input.exclude_restricted_verbatim;
    }

    return {
      calls: [
        {
          interface: "scrutator.search/2",
          project_id: projectId,
          args: searchArgs
        }
      ],
      memo: {
        phase: "searched",
        project_id: projectId
      }
    };
  }

  var memo = isPlainObj(state.memo) ? state.memo : {};

  // Round 1: process search hits; optionally emit scrutator.graph.traverse/1.
  if (state.round === 1 && memo.phase === "searched") {
    var searchRes = Array.isArray(state.results) ? state.results[0] : null;
    if (!isPlainObj(searchRes)) {
      return errResult("failed", "malformed scrutator.search response");
    }
    if (isFlagSet(searchRes.denied) || isFlagSet(searchRes.revoked)) {
      return errResult("denied", String(searchRes.reason || "scrutator search denied"));
    }
    if (isFlagSet(searchRes.unavailable)) {
      return errResult("unavailable", String(searchRes.reason || "scrutator unavailable"));
    }

    var rawHits = extractHitsArray(searchRes);
    if (!rawHits) {
      return errResult("failed", "scrutator.search response missing hits/results array");
    }

    var searchHits = [];
    var seedIds = [];
    var seenSeeds = {};
    for (var i = 0; i < rawHits.length; i++) {
      var nh = normalizeHit(rawHits[i], i + 1, null);
      if (!nh) continue;
      searchHits.push(nh);
      if (seedIds.length < seedLimit && !seenSeeds[nh.chunk_id]) {
        seenSeeds[nh.chunk_id] = true;
        seedIds.push(nh.chunk_id);
      }
    }

    var telemetry = isPlainObj(searchRes.telemetry) ? searchRes.telemetry : null;
    var searchEdges = Array.isArray(searchRes.graph_edges) ? searchRes.graph_edges : [];
    var expandedInDb =
      searchRes.graph_expanded === true ||
      (telemetry !== null &&
        (telemetry.rrf_mode === "4way" || (typeof telemetry.graph_ms === "number" && telemetry.graph_ms > 0)));

    if (expandHops > 0 && !expandedInDb && seedIds.length > 0) {
      var travArgs = {
        namespace: input.namespace,
        seed_chunk_ids: seedIds,
        max_hops: expandHops,
        limit: traverseLimit
      };
      if (Array.isArray(input.edge_types) && input.edge_types.length > 0) {
        travArgs.edge_types = input.edge_types;
      }
      return {
        calls: [
          {
            interface: "scrutator.graph.traverse/1",
            project_id: memo.project_id || projectId,
            args: travArgs
          }
        ],
        memo: {
          phase: "traversed",
          project_id: memo.project_id || projectId,
          search_hits: searchHits,
          telemetry: telemetry,
          graph_edges: searchEdges
        }
      };
    }

    return finalizeResult(searchHits, [], null, searchEdges, telemetry, limit, false);
  }

  // Round 2: process graph traverse results; optionally emit bounded scrutator.fetch/1 calls.
  if (state.round === 2 && memo.phase === "traversed") {
    var travRes = Array.isArray(state.results) ? state.results[0] : null;
    if (!isPlainObj(travRes)) {
      return errResult("failed", "malformed scrutator.graph.traverse response");
    }
    if (isFlagSet(travRes.denied) || isFlagSet(travRes.revoked)) {
      return errResult("denied", String(travRes.reason || "scrutator graph traverse denied"));
    }
    if (isFlagSet(travRes.unavailable)) {
      return errResult("unavailable", String(travRes.reason || "scrutator graph traverse unavailable"));
    }

    var prevHits = Array.isArray(memo.search_hits) ? memo.search_hits : [];
    var inRound0 = {};
    for (var s = 0; s < prevHits.length; s++) {
      inRound0[prevHits[s].chunk_id] = true;
    }

    var rawNeighbors = Array.isArray(travRes.neighbor_chunks)
      ? travRes.neighbor_chunks
      : Array.isArray(travRes.neighbors)
        ? travRes.neighbors
        : Array.isArray(travRes.chunks)
          ? travRes.chunks
          : [];
    var neighborHits = [];
    for (var n = 0; n < rawNeighbors.length; n++) {
      var nn = normalizeHit(rawNeighbors[n], null, 1);
      if (nn) {
        nn.graph_rank = isPosInt(rawNeighbors[n].graph_rank) ? rawNeighbors[n].graph_rank : n + 1;
        neighborHits.push(nn);
      }
    }

    var combinedEdges = (Array.isArray(memo.graph_edges) ? memo.graph_edges : []).concat(
      Array.isArray(travRes.edges) ? travRes.edges : []
    );

    var combinedTelemetry = isPlainObj(memo.telemetry) ? Object.assign({}, memo.telemetry) : {};
    if (isPlainObj(travRes.telemetry) && typeof travRes.telemetry.graph_ms === "number") {
      combinedTelemetry.graph_ms = travRes.telemetry.graph_ms;
    } else if (typeof travRes.graph_ms === "number") {
      combinedTelemetry.graph_ms = travRes.graph_ms;
    }
    if (Object.keys(combinedTelemetry).length === 0) {
      combinedTelemetry = null;
    }

    if (input.fetch_neighbors === true) {
      var toFetch = [];
      var seenFetch = {};
      for (var fidx = 0; fidx < neighborHits.length && toFetch.length < maxFetch; fidx++) {
        var cand = neighborHits[fidx];
        if (!inRound0[cand.chunk_id] && !seenFetch[cand.chunk_id]) {
          seenFetch[cand.chunk_id] = true;
          toFetch.push(cand);
        }
      }
      if (toFetch.length > 0) {
        var fetchCalls = [];
        var fetchIds = [];
        for (var fc = 0; fc < toFetch.length; fc++) {
          var fArgs = {
            by: "chunk_id",
            id: toFetch[fc].chunk_id,
            include: ["content", "provenance"]
          };
          fetchCalls.push({
            interface: "scrutator.fetch/1",
            project_id: memo.project_id || projectId,
            args: fArgs
          });
          fetchIds.push(toFetch[fc].chunk_id);
        }
        return {
          calls: fetchCalls,
          memo: {
            phase: "fetched",
            project_id: memo.project_id || projectId,
            search_hits: prevHits,
            neighbor_hits: neighborHits,
            graph_edges: combinedEdges,
            telemetry: combinedTelemetry,
            fetch_ids: fetchIds
          }
        };
      }
    }

    return finalizeResult(prevHits, neighborHits, null, combinedEdges, combinedTelemetry, limit, true);
  }

  // Round 3: attach fetched neighbor content and return deterministically fused 4-way RRF result.
  if (state.round === 3 && memo.phase === "fetched") {
    var fetchResults = Array.isArray(state.results) ? state.results : [];
    var fetchIds = Array.isArray(memo.fetch_ids) ? memo.fetch_ids : [];
    var fetchedMap = {};
    for (var fi = 0; fi < fetchIds.length && fi < fetchResults.length; fi++) {
      var fr = fetchResults[fi];
      if (isPlainObj(fr) && !isFlagSet(fr.denied) && !isFlagSet(fr.unavailable)) {
        fetchedMap[fetchIds[fi]] = fr;
      }
    }
    return finalizeResult(
      Array.isArray(memo.search_hits) ? memo.search_hits : [],
      Array.isArray(memo.neighbor_hits) ? memo.neighbor_hits : [],
      fetchedMap,
      Array.isArray(memo.graph_edges) ? memo.graph_edges : [],
      memo.telemetry || null,
      limit,
      true
    );
  }

  return errResult("failed", "unexpected program round or state");
}
