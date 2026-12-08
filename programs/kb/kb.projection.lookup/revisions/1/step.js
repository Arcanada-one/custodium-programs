/**
 * Custodium pure-step/1 program: kb.projection.lookup
 * Bounded read-only lookup over authorized KB projections (KB-01).
 * Excludes revoked/archived/incompatible records, surfaces stale_unavailable explicitly,
 * and never confers execution rights from search results.
 */
export function step(input, state) {
  const phase = state && state.phase ? state.phase : "init";
  const limit = input.limit || 10;
  const requireFresh = input.requireFreshGeneration !== false;

  if (phase === "init") {
    return {
      kind: "call",
      memo: { phase: "searched", limit: limit, requireFresh: requireFresh },
      calls: [
        {
          id: "search_projection",
          ref: "kb.projection.search/1",
          input: {
            namespace: input.namespace,
            query: input.query,
            kind: input.kind || null,
            limit: limit
          }
        }
      ]
    };
  }

  if (phase === "searched") {
    const res = state.results && state.results.search_projection;
    if (!res) {
      return { kind: "done", output: { status: "stale_unavailable", records: [], reason: "index unavailable" } };
    }
    if (res.denied === true) {
      return { kind: "done", output: { status: "denied", records: [], reason: res.reason || "projection read denied" } };
    }
    if (res.unavailable === true || (state.memo && state.memo.requireFresh && res.stale === true)) {
      return {
        kind: "done",
        output: {
          status: "stale_unavailable",
          generation: res.generation || "",
          records: [],
          reason: res.reason || "projection index stale or unavailable"
        }
      };
    }
    const hits = Array.isArray(res.items) ? res.items : [];
    const active = [];
    for (let i = 0; i < hits.length && active.length < limit; i++) {
      const h = hits[i];
      if (!h || h.revoked === true || h.archived === true || h.incompatible === true) {
        continue;
      }
      active.push({
        id: String(h.id || ""),
        kind: h.kind || "reference",
        revision: String(h.revision || ""),
        owner: String(h.owner || ""),
        visibility: h.visibility || "scoped",
        admitted_for_execution: false
      });
    }
    return {
      kind: "done",
      output: {
        status: "ok",
        generation: String(res.generation || ""),
        records: active
      }
    };
  }

  return { kind: "done", output: { status: "failed", records: [], reason: "unknown phase" } };
}
