// Custodium pure-step/1 program: cubrim.benchmark.get_overall_standings (contract r2, QuickJS host ABI)
// Read-only ranking of the published Cubrim world-benchmark overall aggregate.
// Plans exactly one call to cubrim.benchmark.world_snapshot/1 (the host fetches and bounds the public
// endpoint and projects only task, generated, code_sha, corpora, archiver_order, aggregate_overall),
// then validates that shape strictly, ranks, applies the limit and the 4 KiB output bound.
// Any invalid upstream shape throws, which the host reports as a failed program: never an empty success.

var MAX_ROWS = 20;
var MAX_OUTPUT_BYTES = 4096;
var METRIC = "aggregate_compressed_to_original_ratio_lower_is_better";

function fail(msg) {
  throw new Error("cubrim standings: " + msg);
}

function isPlainObj(v) {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

function isStr(v, max) {
  return typeof v === "string" && v.length >= 1 && v.length <= max;
}

function utf8Len(s) {
  var n = 0;
  for (var i = 0; i < s.length; i++) {
    var c = s.charCodeAt(i);
    if (c < 0x80) n += 1;
    else if (c < 0x800) n += 2;
    else if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length) { n += 4; i++; }
    else n += 3;
  }
  return n;
}

function step(input, state) {
  var limit = input && input.limit !== undefined ? input.limit : 10;
  if (typeof limit !== "number" || Math.floor(limit) !== limit || limit < 1 || limit > MAX_ROWS) {
    fail("limit must be an integer from 1 to 20");
  }

  if (!state || state.round === 0) {
    return {
      calls: [
        {
          interface: "cubrim.benchmark.world_snapshot/1",
          project_id: "cubrim",
          args: {}
        }
      ],
      memo: { limit: limit }
    };
  }

  var snap = state.results && Array.isArray(state.results) ? state.results[0] : null;
  if (!isPlainObj(snap)) fail("upstream snapshot must be an object");

  if (!isStr(snap.task, 64)) fail("task must be a string of 1-64 characters");
  if (typeof snap.generated !== "string" || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(snap.generated)) {
    fail("generated must be a YYYY-MM-DD date");
  }
  // The upstream code_sha is "<40 hex commit>" optionally followed by "+tag:...+cli-sha256:..." build markers.
  // Only the leading 40 hex characters are published; if they are not 40 lowercase hex, the program fails.
  if (typeof snap.code_sha !== "string" || !/^[0-9a-f]{40}/.test(snap.code_sha)) {
    fail("code_sha must start with a 40-hex commit");
  }
  var corpora = snap.corpora;
  if (!Array.isArray(corpora) || corpora.length > 8) fail("corpora must be an array of at most 8 names");
  for (var c = 0; c < corpora.length; c++) {
    if (!isStr(corpora[c], 32)) fail("corpus name must be a string of 1-32 characters");
  }
  var order = snap.archiver_order;
  if (!Array.isArray(order) || order.length === 0 || order.length > 64) fail("archiver_order must be a non-empty array");
  var seen = {};
  for (var o = 0; o < order.length; o++) {
    if (!isStr(order[o], 32) || seen[order[o]] === true) fail("archiver_order has an invalid or duplicate name");
    seen[order[o]] = true;
  }
  var agg = snap.aggregate_overall;
  if (!isPlainObj(agg)) fail("aggregate_overall must be an object");
  for (var k in agg) {
    if (Object.prototype.hasOwnProperty.call(agg, k) && seen[k] !== true) fail("aggregate_overall key not in archiver_order");
  }

  var rows = [];
  for (var i = 0; i < order.length; i++) {
    var name = order[i];
    if (!Object.prototype.hasOwnProperty.call(agg, name)) continue;
    var ratio = agg[name];
    if (ratio === null) continue; // unmeasured: cannot be ranked
    if (typeof ratio !== "number" || !isFinite(ratio) || ratio <= 0 || ratio > 10) {
      fail("aggregate ratio must be a number above 0 and at most 10");
    }
    rows.push({ idx: i, archiver: name, ratio: ratio });
  }
  if (rows.length === 0) fail("no measured archiver to rank");
  rows.sort(function (a, b) { return a.ratio !== b.ratio ? a.ratio - b.ratio : a.idx - b.idx; });

  var out = {
    source_task: snap.task,
    generated: snap.generated,
    code_sha: snap.code_sha.slice(0, 40),
    corpora: corpora,
    metric: METRIC,
    complete: true,
    standings: []
  };
  var want = Math.min(limit, rows.length);
  for (var r = 0; r < want; r++) {
    out.standings.push({
      rank: r + 1,
      archiver: rows[r].archiver,
      aggregate_ratio: rows[r].ratio
    });
  }
  // 4 KiB bound counted in UTF-8 bytes: drop the lowest-ranked rows first, never alter a kept row.
  // Dropping rows to fit the bound is never silent: complete becomes false (the limit alone does not change it).
  while (out.standings.length > 1 && utf8Len(JSON.stringify(out)) > MAX_OUTPUT_BYTES) {
    out.standings.pop();
    out.complete = false;
  }
  if (utf8Len(JSON.stringify(out)) > MAX_OUTPUT_BYTES) fail("result exceeds 4096 bytes");
  return { result: out };
}
