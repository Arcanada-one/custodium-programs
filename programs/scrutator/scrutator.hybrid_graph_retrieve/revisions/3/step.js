// Custodium pure-step/1 program: scrutator.hybrid_graph_retrieve r3 (QuickJS host ABI)
// Adds deterministic context budgeting: max_context_tokens (default 3500, 200..16000),
// max_chunk_chars (default 1200, 100..8000), and compact_mode (default true) with overlapping
// (package_id, page_start, page_end) deduplication and boilerplate stripping while preserving
// all required KC2/citation/graph provenance fields.
// Single-call hybrid vector + sparse + FTS + bounded 1-2 hop graph retrieval + optional
// bounded neighbor fetch with deterministic 4-way RRF (k=60) fusion, deduplicated by
// chunk_id and sorted by (-score, chunk_id). Zero LLM reranker side-effects, zero host callables.

var DEFAULT_PROJECT_ID = "scrutator";
var RRF_K = 60;
var MAX_FETCH_CALLS = 6; // 1 search + 1 traverse + <= 6 fetches <= 8 max_calls
var MAX_OUTPUT_BYTES = 1048576; // 1 MiB
var DEFAULT_MAX_CONTEXT_TOKENS = 3500;
var MIN_CONTEXT_TOKENS = 200;
var MAX_CONTEXT_TOKENS = 16000;
var DEFAULT_MAX_CHUNK_CHARS = 1200;
var MIN_CHUNK_CHARS = 100;
var MAX_CHUNK_CHARS = 8000;
var NAMESPACE_RE = /^[a-z0-9][a-z0-9._-]{0,127}$/;

var PRESERVED_META_KEYS = [
  "package_id",
  "object_id",
  "page_start",
  "page_end",
  "source_type",
  "quality_status",
  "rights_license_class",
  "kc2_admission",
  "dedup_key",
  "graph_neighbors"
];

var PRESERVED_CITATION_KEYS = [
  "chunk_id",
  "doc_id",
  "source_path",
  "page_start",
  "page_end",
  "package_id",
  "object_id",
  "graph_hop"
];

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

function estimateCharsTokens(chars) {
  return chars > 0 ? Math.ceil(chars / 4) : 0;
}

function estimateObjTokens(obj) {
  return estimateCharsTokens(JSON.stringify(obj).length);
}

function errResult(status, reason, maxContextTokens) {
  var cap =
    isPosInt(maxContextTokens) && maxContextTokens >= MIN_CONTEXT_TOKENS && maxContextTokens <= MAX_CONTEXT_TOKENS
      ? maxContextTokens
      : DEFAULT_MAX_CONTEXT_TOKENS;
  return {
    result: {
      status: status,
      hits: [],
      graph_edges: [],
      telemetry: null,
      returned_tokens: 0,
      max_context_tokens: cap,
      budget_truncated: false,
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

function pickField(raw, citation, metadata, key) {
  if (isPlainObj(raw) && raw[key] !== undefined && raw[key] !== null) return raw[key];
  if (isPlainObj(metadata) && metadata[key] !== undefined && metadata[key] !== null) return metadata[key];
  if (isPlainObj(citation) && citation[key] !== undefined && citation[key] !== null) return citation[key];
  return undefined;
}

function normalizeHit(raw, fallbackRank, graphHopDefault) {
  var cid = extractChunkId(raw);
  if (!cid) return null;
  var citation = isPlainObj(raw.citation) ? raw.citation : null;
  var metadata = isPlainObj(raw.metadata) ? raw.metadata : null;
  var out = {
    chunk_id: cid,
    content: typeof raw.content === "string" ? raw.content : (typeof raw.text === "string" ? raw.text : ""),
    source_path: typeof raw.source_path === "string" ? raw.source_path : null,
    citation: citation,
    metadata: metadata,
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
  if (out.source_path === null && citation && typeof citation.source_path === "string") {
    out.source_path = citation.source_path;
  }
  for (var i = 0; i < PRESERVED_META_KEYS.length; i++) {
    var k = PRESERVED_META_KEYS[i];
    var v = pickField(raw, citation, metadata, k);
    if (v !== undefined) {
      out[k] = v;
    }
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

function truncateContent(text, maxChars, compactMode) {
  var s = typeof text === "string" ? text : "";
  if (compactMode) {
    s = s.replace(/\r\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
  }
  if (s.length <= maxChars) {
    return { text: s, truncated: false };
  }
  if (maxChars <= 1) {
    return { text: "…", truncated: true };
  }
  var cut = maxChars - 1;
  var slice = s.slice(0, cut);
  var minBoundary = Math.floor(cut * 0.85);
  var lastWs = -1;
  for (var i = slice.length - 1; i >= minBoundary; i--) {
    var ch = slice.charAt(i);
    if (ch === " " || ch === "\n" || ch === "\t") {
      lastWs = i;
      break;
    }
  }
  if (lastWs >= minBoundary) {
    slice = slice.slice(0, lastWs);
  }
  return { text: slice.replace(/\s+$/, "") + "…", truncated: true };
}

function compactObjectByKeys(obj, keys) {
  if (!isPlainObj(obj)) return null;
  var out = {};
  var count = 0;
  for (var i = 0; i < keys.length; i++) {
    var k = keys[i];
    if (obj[k] !== undefined) {
      out[k] = obj[k];
      count++;
    }
  }
  return count > 0 ? out : null;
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

function buildHitObject(entry, maxChunkChars, compactMode) {
  var score = computeRrfScore(entry);
  var tr = truncateContent(entry.content, maxChunkChars, compactMode);
  var hitObj = {
    chunk_id: entry.chunk_id,
    score: score,
    content: tr.text
  };
  if (entry.source_path !== null && entry.source_path !== undefined) {
    hitObj.source_path = entry.source_path;
  }
  if (entry.graph_hop !== null && entry.graph_hop !== undefined) {
    hitObj.graph_hop = entry.graph_hop;
  }

  for (var i = 0; i < PRESERVED_META_KEYS.length; i++) {
    var k = PRESERVED_META_KEYS[i];
    var v = entry[k];
    if (v !== undefined) {
      if (k === "graph_neighbors") {
        if (Array.isArray(v)) hitObj.graph_neighbors = v;
      } else {
        hitObj[k] = v;
      }
    }
  }

  if (compactMode) {
    var cCit = compactObjectByKeys(entry.citation, PRESERVED_CITATION_KEYS);
    if (cCit !== null) hitObj.citation = cCit;
    var cMeta = compactObjectByKeys(entry.metadata, PRESERVED_META_KEYS);
    if (cMeta !== null) hitObj.metadata = cMeta;
  } else {
    if (entry.citation !== null) hitObj.citation = entry.citation;
    if (entry.metadata !== null) hitObj.metadata = entry.metadata;
  }

  return hitObj;
}

function overlapsRange(rangesByPkg, pkgId, pageStart, pageEnd) {
  var list = rangesByPkg[pkgId];
  if (!list) return false;
  for (var i = 0; i < list.length; i++) {
    var r = list[i];
    if (pageStart <= r.end && pageEnd >= r.start) {
      return true;
    }
  }
  return false;
}

function recordRange(rangesByPkg, pkgId, pageStart, pageEnd) {
  if (!rangesByPkg[pkgId]) rangesByPkg[pkgId] = [];
  rangesByPkg[pkgId].push({ start: pageStart, end: pageEnd });
}

function finalizeResult(
  searchHits,
  neighborHits,
  fetchedMap,
  graphEdges,
  telemetry,
  limit,
  usedTraverse,
  budgetCfg
) {
  var maxContextTokens = budgetCfg.maxContextTokens;
  var maxChunkChars = budgetCfg.maxChunkChars;
  var compactMode = budgetCfg.compactMode;

  var byId = {};
  var orderKeys = [];

  for (var i = 0; i < searchHits.length; i++) {
    var sh = searchHits[i];
    if (!byId[sh.chunk_id]) {
      byId[sh.chunk_id] = Object.assign({}, sh);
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
      var entry = Object.assign({}, nh, {
        dense_rank: null,
        sparse_rank: null,
        fts_rank: null,
        graph_rank: gRank,
        search_rank: null
      });
      if (fetched) {
        if (typeof fetched.content === "string" && fetched.content.length > 0) entry.content = fetched.content;
        if (isPlainObj(fetched.citation)) entry.citation = fetched.citation;
        if (typeof fetched.source_path === "string" && fetched.source_path.length > 0) {
          entry.source_path = fetched.source_path;
        } else if (typeof fetched.path === "string" && fetched.path.length > 0) {
          entry.source_path = fetched.path;
        }
        if (isPlainObj(fetched.metadata)) entry.metadata = fetched.metadata;
        for (var pk = 0; pk < PRESERVED_META_KEYS.length; pk++) {
          var key = PRESERVED_META_KEYS[pk];
          if (entry[key] === undefined) {
            var pv = pickField(fetched, entry.citation, entry.metadata, key);
            if (pv !== undefined) entry[key] = pv;
          }
        }
      }
      byId[nh.chunk_id] = entry;
      orderKeys.push(nh.chunk_id);
    }
  }

  var candidates = [];
  for (var k = 0; k < orderKeys.length; k++) {
    candidates.push(buildHitObject(byId[orderKeys[k]], maxChunkChars, compactMode));
  }

  // Deterministic sort: (-score, chunk_id)
  candidates.sort(function (a, b) {
    if (a.score !== b.score) return b.score - a.score;
    return a.chunk_id < b.chunk_id ? -1 : a.chunk_id > b.chunk_id ? 1 : 0;
  });

  // In compact_mode=true, deduplicate overlapping (package_id, page_start, page_end) and dedup_key hits.
  var deduped = [];
  if (compactMode) {
    var rangesByPkg = {};
    var seenDedupKeys = {};
    for (var d = 0; d < candidates.length; d++) {
      var cand = candidates[d];
      if (typeof cand.dedup_key === "string" && cand.dedup_key.length > 0) {
        if (seenDedupKeys[cand.dedup_key]) continue;
        seenDedupKeys[cand.dedup_key] = true;
      }
      var pkgId = typeof cand.package_id === "string" && cand.package_id.length > 0 ? cand.package_id : null;
      var pStart = isPosInt(cand.page_start) ? cand.page_start : null;
      var pEnd = isPosInt(cand.page_end) ? cand.page_end : pStart;
      if (pkgId !== null && pStart !== null) {
        if (pEnd < pStart) pEnd = pStart;
        if (overlapsRange(rangesByPkg, pkgId, pStart, pEnd)) {
          continue;
        }
        recordRange(rangesByPkg, pkgId, pStart, pEnd);
      }
      deduped.push(cand);
    }
  } else {
    deduped = candidates;
  }

  if (deduped.length > limit) {
    deduped = deduped.slice(0, limit);
  }

  // Cumulative token budgeting over hits and graph_edges.
  var keptHits = [];
  var usedTokens = 0;
  var budgetTruncated = false;

  for (var h = 0; h < deduped.length; h++) {
    var hit = deduped[h];
    var hitTokens = estimateObjTokens(hit);
    if (usedTokens + hitTokens > maxContextTokens) {
      if (keptHits.length === 0 && hit.content.length > 0) {
        // Fit at least the top hit by trimming content to remaining budget.
        var withoutContent = Object.assign({}, hit, { content: "" });
        var overheadChars = JSON.stringify(withoutContent).length;
        var maxCharsAllowed = Math.max(16, maxContextTokens * 4 - overheadChars);
        var fitted = truncateContent(hit.content, Math.min(maxChunkChars, maxCharsAllowed), compactMode);
        hit = Object.assign({}, hit, { content: fitted.text });
        hitTokens = estimateObjTokens(hit);
        keptHits.push(hit);
        usedTokens += hitTokens;
      }
      budgetTruncated = true;
      break;
    }
    keptHits.push(hit);
    usedTokens += hitTokens;
  }

  var allEdges = dedupeEdges(graphEdges || []);
  var keptEdges = [];
  for (var e = 0; e < allEdges.length; e++) {
    var edgeTokens = estimateObjTokens(allEdges[e]);
    if (usedTokens + edgeTokens > maxContextTokens) {
      budgetTruncated = true;
      break;
    }
    keptEdges.push(allEdges[e]);
    usedTokens += edgeTokens;
  }

  var telOut = isPlainObj(telemetry) ? Object.assign({}, telemetry) : null;
  if (telOut && usedTraverse) {
    telOut.rrf_mode = "4way";
  }

  var out = {
    status: "ok",
    hits: keptHits,
    graph_edges: keptEdges,
    telemetry: telOut,
    returned_tokens: usedTokens,
    max_context_tokens: maxContextTokens,
    budget_truncated: budgetTruncated
  };

  while (out.hits.length > 1 && utf8Len(JSON.stringify(out)) > MAX_OUTPUT_BYTES) {
    var popped = out.hits.pop();
    out.returned_tokens = Math.max(0, out.returned_tokens - estimateObjTokens(popped));
    out.budget_truncated = true;
  }

  return { result: out };
}

function step(input, state) {
  if (!isPlainObj(input)) {
    return errResult("failed", "input must be an object", DEFAULT_MAX_CONTEXT_TOKENS);
  }

  var maxContextTokens = DEFAULT_MAX_CONTEXT_TOKENS;
  if (input.max_context_tokens !== undefined) {
    if (
      !isPosInt(input.max_context_tokens) ||
      input.max_context_tokens < MIN_CONTEXT_TOKENS ||
      input.max_context_tokens > MAX_CONTEXT_TOKENS
    ) {
      return errResult("failed", "max_context_tokens must be an integer in 200..16000", DEFAULT_MAX_CONTEXT_TOKENS);
    }
    maxContextTokens = input.max_context_tokens;
  }

  var maxChunkChars = DEFAULT_MAX_CHUNK_CHARS;
  if (input.max_chunk_chars !== undefined) {
    if (
      !isPosInt(input.max_chunk_chars) ||
      input.max_chunk_chars < MIN_CHUNK_CHARS ||
      input.max_chunk_chars > MAX_CHUNK_CHARS
    ) {
      return errResult("failed", "max_chunk_chars must be an integer in 100..8000", maxContextTokens);
    }
    maxChunkChars = input.max_chunk_chars;
  }

  var compactMode = input.compact_mode !== false;
  var budgetCfg = {
    maxContextTokens: maxContextTokens,
    maxChunkChars: maxChunkChars,
    compactMode: compactMode
  };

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
      return errResult("failed", "query must be a non-empty string", maxContextTokens);
    }
    if (typeof input.namespace !== "string" || !NAMESPACE_RE.test(input.namespace)) {
      return errResult("failed", "invalid namespace", maxContextTokens);
    }
    if (isPlainObj(input.filters)) {
      var f = input.filters;
      if (isPosInt(f.page_min) && isPosInt(f.page_max) && f.page_min > f.page_max) {
        return errResult("failed", "filters.page_min cannot exceed filters.page_max", maxContextTokens);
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
      return errResult("failed", "malformed scrutator.search response", maxContextTokens);
    }
    if (isFlagSet(searchRes.denied) || isFlagSet(searchRes.revoked)) {
      return errResult("denied", String(searchRes.reason || "scrutator search denied"), maxContextTokens);
    }
    if (isFlagSet(searchRes.unavailable)) {
      return errResult("unavailable", String(searchRes.reason || "scrutator unavailable"), maxContextTokens);
    }

    var rawHits = extractHitsArray(searchRes);
    if (!rawHits) {
      return errResult("failed", "scrutator.search response missing hits/results array", maxContextTokens);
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

    return finalizeResult(searchHits, [], null, searchEdges, telemetry, limit, false, budgetCfg);
  }

  // Round 2: process graph traverse results; optionally emit bounded scrutator.fetch/1 calls.
  if (state.round === 2 && memo.phase === "traversed") {
    var travRes = Array.isArray(state.results) ? state.results[0] : null;
    if (!isPlainObj(travRes)) {
      return errResult("failed", "malformed scrutator.graph.traverse response", maxContextTokens);
    }
    if (isFlagSet(travRes.denied) || isFlagSet(travRes.revoked)) {
      return errResult("denied", String(travRes.reason || "scrutator graph traverse denied"), maxContextTokens);
    }
    if (isFlagSet(travRes.unavailable)) {
      return errResult("unavailable", String(travRes.reason || "scrutator graph traverse unavailable"), maxContextTokens);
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

    return finalizeResult(prevHits, neighborHits, null, combinedEdges, combinedTelemetry, limit, true, budgetCfg);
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
      true,
      budgetCfg
    );
  }

  return errResult("failed", "unexpected program round or state", maxContextTokens);
}
