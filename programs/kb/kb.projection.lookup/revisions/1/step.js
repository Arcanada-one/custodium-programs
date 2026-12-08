// Custodium pure-step/1 program: kb.projection.lookup (QuickJS host ABI)
// Bounded read-only lookup over authorized KB projections (KB-01).
// Fails closed on malformed host results, missing memo, and non-boolean revocation flags.
function isFlagSet(val) {
  return val !== undefined && val !== null && val !== false;
}

function step(input, state) {
  var limit = input.limit || 10;
  var requireFresh = input.requireFreshGeneration !== false;

  if (!state || state.round === 0) {
    return {
      calls: [
        {
          interface: "kb.projection.search/1",
          args: {
            namespace: input.namespace,
            query: input.query,
            kind: input.kind || null,
            limit: limit
          }
        }
      ],
      memo: { requireFresh: requireFresh, limit: limit }
    };
  }

  var res = state.results && Array.isArray(state.results) ? state.results[0] : null;
  if (!res || typeof res !== "object" || Array.isArray(res)) {
    return { result: { status: "failed", records: [], reason: "malformed host result" } };
  }
  if (isFlagSet(res.denied)) {
    return { result: { status: "denied", records: [], reason: String(res.reason || "projection read denied") } };
  }
  if (isFlagSet(res.unavailable)) {
    return {
      result: {
        status: "stale_unavailable",
        generation: typeof res.generation === "string" ? res.generation : "",
        records: [],
        reason: String(res.reason || "projection index unavailable")
      }
    };
  }
  if (requireFresh && isFlagSet(res.stale)) {
    return {
      result: {
        status: "stale_unavailable",
        generation: typeof res.generation === "string" ? res.generation : "",
        records: [],
        reason: String(res.reason || "projection index stale")
      }
    };
  }
  if (!Array.isArray(res.items) || typeof res.generation !== "string" || res.generation.length === 0) {
    return { result: { status: "failed", records: [], reason: "malformed host result: items array and generation required" } };
  }

  var active = [];
  for (var i = 0; i < res.items.length && active.length < limit; i++) {
    var h = res.items[i];
    if (!h || typeof h !== "object" || Array.isArray(h)) {
      return { result: { status: "failed", records: [], reason: "malformed projection record" } };
    }
    if (isFlagSet(h.revoked) || isFlagSet(h.archived) || isFlagSet(h.incompatible)) {
      continue;
    }
    if (typeof h.id !== "string" || !h.id || typeof h.revision !== "string" || !h.revision || typeof h.owner !== "string" || !h.owner) {
      return { result: { status: "failed", records: [], reason: "malformed projection record fields" } };
    }
    active.push({
      id: h.id,
      kind: typeof h.kind === "string" ? h.kind : "reference",
      revision: h.revision,
      owner: h.owner,
      visibility: typeof h.visibility === "string" ? h.visibility : "scoped",
      admitted_for_execution: false
    });
  }

  return {
    result: {
      status: "ok",
      generation: res.generation,
      records: active
    }
  };
}
