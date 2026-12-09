// Custodium pure-step/1 program: kb.projection.lookup r2 (QuickJS host ABI)
// Bounded read-only lookup over authorized KB projections (KB-01) with explicit project_id
// on planned calls for served Gateway.execute dispatch.
// Fails closed on malformed host results, invalid enums, and non-boolean revocation flags.

function isFlagSet(val) {
  return val !== undefined && val !== null && val !== false;
}

function isPlainObj(val) {
  return val !== null && typeof val === "object" && !Array.isArray(val);
}

var VALID_KINDS = { project: true, operation: true, program: true, reference: true };
var VALID_VISIBILITY = { public: true, workspace: true, scoped: true };

function step(input, state) {
  var limit = input.limit || 10;
  var requireFresh = input.requireFreshGeneration !== false;

  if (!state || state.round === 0) {
    return {
      calls: [
        {
          interface: "kb.projection.search/1",
          project_id: input.project_id,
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
  if (!isPlainObj(res)) {
    return {
      result: {
        status: "failed",
        project_id: input.project_id,
        records: [],
        reason: "malformed host result"
      }
    };
  }
  if (isFlagSet(res.denied) || isFlagSet(res.revoked)) {
    return {
      result: {
        status: "denied",
        project_id: input.project_id,
        records: [],
        reason: String(res.reason || "projection read denied")
      }
    };
  }
  if (isFlagSet(res.unavailable)) {
    return {
      result: {
        status: "stale_unavailable",
        project_id: input.project_id,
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
        project_id: input.project_id,
        generation: typeof res.generation === "string" ? res.generation : "",
        records: [],
        reason: String(res.reason || "projection index stale")
      }
    };
  }
  if (!Array.isArray(res.items) || typeof res.generation !== "string" || res.generation.length === 0) {
    return {
      result: {
        status: "failed",
        project_id: input.project_id,
        records: [],
        reason: "malformed host result: items array and generation required"
      }
    };
  }

  var active = [];
  for (var i = 0; i < res.items.length && active.length < limit; i++) {
    var h = res.items[i];
    if (!isPlainObj(h)) {
      return {
        result: {
          status: "failed",
          project_id: input.project_id,
          records: [],
          reason: "malformed projection record"
        }
      };
    }
    if (isFlagSet(h.revoked) || isFlagSet(h.archived) || isFlagSet(h.incompatible)) {
      continue;
    }
    if (typeof h.id !== "string" || !h.id || typeof h.revision !== "string" || !h.revision || typeof h.owner !== "string" || !h.owner) {
      return {
        result: {
          status: "failed",
          project_id: input.project_id,
          records: [],
          reason: "malformed projection record fields"
        }
      };
    }
    var kind = h.kind === undefined ? "reference" : h.kind;
    var vis = h.visibility === undefined ? "scoped" : h.visibility;
    if (typeof kind !== "string" || !VALID_KINDS[kind] || typeof vis !== "string" || !VALID_VISIBILITY[vis]) {
      return {
        result: {
          status: "failed",
          project_id: input.project_id,
          records: [],
          reason: "unsupported projection record kind or visibility"
        }
      };
    }
    active.push({
      id: h.id,
      kind: kind,
      revision: h.revision,
      owner: h.owner,
      visibility: vis,
      admitted_for_execution: false
    });
  }

  return {
    result: {
      status: "ok",
      project_id: input.project_id,
      generation: res.generation,
      records: active
    }
  };
}
