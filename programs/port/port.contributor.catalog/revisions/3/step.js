// Custodium pure-step/1 program: port.contributor.catalog r3 (QuickJS host ABI)
// Portable 5-port contributor fixture exercising equivalent identity, search, knowledge,
// deterministic synthetic model (0 paid calls), and provider ports (PORT-01-2/3/4).
// Every planned call carries project_id for served Gateway.execute dispatch.
// Fails closed on denial, revocation, staleness, unexpected paid calls, missing memo principal,
// or contradictory/unadmitted equivalent-route fallback.

function isFlagSet(val) {
  return val !== undefined && val !== null && val !== false;
}

function failOut(input, status, ports, reason, extra) {
  var out = {
    status: status,
    project_id: input.project_id,
    namespace: input.namespace,
    providerBinding: input.providerBinding,
    modelBinding: input.modelBinding,
    portsExercised: ports,
    items: [],
    usedEquivalentRoute: false,
    reason: reason
  };
  if (extra) {
    if (extra.principal) out.principal = extra.principal;
    if (extra.searchGeneration) out.searchGeneration = extra.searchGeneration;
    if (extra.knowledgeGeneration) out.knowledgeGeneration = extra.knowledgeGeneration;
  }
  return { result: out };
}

function isPlainObj(v) {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

function step(input, state) {
  var limit = input.limit || 20;
  var requireFresh = input.requireFreshKnowledge !== false;

  // Round 0: Identity port
  if (!state || state.round === 0) {
    return {
      calls: [
        {
          interface: "port.identity.whoami/1",
          project_id: input.project_id,
          args: { namespace: input.namespace }
        }
      ],
      memo: { phase: "identity", limit: limit, requireFresh: requireFresh }
    };
  }

  var firstResult = state.results && Array.isArray(state.results) ? state.results[0] : null;

  // Round 1: Verify identity -> Search port
  if (state.round === 1) {
    var ports1 = ["identity"];
    if (!isPlainObj(firstResult)) {
      return failOut(input, "failed", ports1, "malformed identity port result", null);
    }
    if (isFlagSet(firstResult.denied) || isFlagSet(firstResult.revoked)) {
      return failOut(input, "denied", ports1, String(firstResult.reason || "identity port denied or revoked"), null);
    }
    if (isFlagSet(firstResult.unavailable) || isFlagSet(firstResult.incompatible)) {
      return failOut(input, "unavailable", ports1, String(firstResult.reason || "identity port unavailable"), null);
    }
    if (typeof firstResult.principal !== "string" || !firstResult.principal) {
      return failOut(input, "denied", ports1, "identity port returned no principal", null);
    }
    if (typeof firstResult.namespace === "string" && firstResult.namespace !== input.namespace) {
      return failOut(input, "denied", ports1, "identity namespace does not match requested namespace", null);
    }
    return {
      calls: [
        {
          interface: "port.search.query/1",
          project_id: input.project_id,
          args: {
            namespace: input.namespace,
            query: input.query,
            limit: limit
          }
        }
      ],
      memo: {
        phase: "search",
        principal: firstResult.principal,
        limit: limit,
        requireFresh: requireFresh
      }
    };
  }

  // Subsequent rounds require verified principal in memo
  var memo = isPlainObj(state.memo) ? state.memo : {};
  var principal = typeof memo.principal === "string" ? memo.principal : "";
  if (!principal) {
    return failOut(input, "denied", ["identity"], "missing principal in step state", null);
  }

  // Round 2: Verify search -> Knowledge port
  if (state.round === 2) {
    var ports2 = ["identity", "search"];
    if (!isPlainObj(firstResult)) {
      return failOut(input, "failed", ports2, "malformed search port result", { principal: principal });
    }
    if (isFlagSet(firstResult.denied) || isFlagSet(firstResult.revoked)) {
      return failOut(input, "denied", ports2, String(firstResult.reason || "search port denied"), { principal: principal });
    }
    if (isFlagSet(firstResult.unavailable) || isFlagSet(firstResult.incompatible)) {
      return failOut(input, "unavailable", ports2, String(firstResult.reason || "search port unavailable"), { principal: principal });
    }
    if (!Array.isArray(firstResult.hits) || typeof firstResult.generation !== "string" || !firstResult.generation) {
      return failOut(input, "failed", ports2, "search port requires hits array and generation", { principal: principal });
    }
    var hitIds = [];
    for (var hi = 0; hi < firstResult.hits.length && hitIds.length < limit; hi++) {
      var h = firstResult.hits[hi];
      if (!isPlainObj(h) || typeof h.id !== "string" || !h.id) {
        return failOut(input, "failed", ports2, "malformed search hit entry", { principal: principal });
      }
      hitIds.push(h.id);
    }
    return {
      calls: [
        {
          interface: "port.knowledge.lookup/1",
          project_id: input.project_id,
          args: {
            namespace: input.namespace,
            ids: hitIds,
            limit: limit
          }
        }
      ],
      memo: {
        phase: "knowledge",
        principal: principal,
        limit: limit,
        requireFresh: requireFresh,
        searchGeneration: firstResult.generation
      }
    };
  }

  var searchGen = typeof memo.searchGeneration === "string" ? memo.searchGeneration : "";

  // Round 3: Verify knowledge -> Model port (deterministic synthetic, 0 paid calls)
  if (state.round === 3) {
    var ports3 = ["identity", "search", "knowledge"];
    if (!isPlainObj(firstResult)) {
      return failOut(input, "failed", ports3, "malformed knowledge port result", { principal: principal, searchGeneration: searchGen });
    }
    if (isFlagSet(firstResult.denied) || isFlagSet(firstResult.revoked)) {
      return failOut(input, "denied", ports3, String(firstResult.reason || "knowledge port denied"), { principal: principal, searchGeneration: searchGen });
    }
    if (isFlagSet(firstResult.unavailable) || isFlagSet(firstResult.incompatible)) {
      return failOut(input, "unavailable", ports3, String(firstResult.reason || "knowledge port unavailable"), { principal: principal, searchGeneration: searchGen });
    }
    if (requireFresh && isFlagSet(firstResult.stale)) {
      return failOut(input, "unavailable", ports3, String(firstResult.reason || "knowledge projection stale"), { principal: principal, searchGeneration: searchGen });
    }
    if (!Array.isArray(firstResult.records) || typeof firstResult.generation !== "string" || !firstResult.generation) {
      return failOut(input, "failed", ports3, "knowledge port requires records array and generation", { principal: principal, searchGeneration: searchGen });
    }
    var activeKnowledge = [];
    var candidateIds = [];
    for (var ki = 0; ki < firstResult.records.length && activeKnowledge.length < limit; ki++) {
      var rec = firstResult.records[ki];
      if (!isPlainObj(rec)) {
        return failOut(input, "failed", ports3, "malformed knowledge record", { principal: principal, searchGeneration: searchGen });
      }
      if (isFlagSet(rec.revoked) || isFlagSet(rec.archived) || isFlagSet(rec.incompatible)) {
        continue;
      }
      if (typeof rec.id !== "string" || !rec.id || typeof rec.revision !== "string" || !rec.revision || typeof rec.owner !== "string" || !rec.owner) {
        return failOut(input, "failed", ports3, "malformed knowledge record fields", { principal: principal, searchGeneration: searchGen });
      }
      activeKnowledge.push({
        id: rec.id,
        revision: rec.revision,
        owner: rec.owner,
        admittedForExecution: false
      });
      candidateIds.push(rec.id);
    }
    return {
      calls: [
        {
          interface: "port.model.classify/1",
          project_id: input.project_id,
          args: {
            namespace: input.namespace,
            modelBinding: input.modelBinding,
            query: input.query,
            candidateIds: candidateIds
          }
        }
      ],
      memo: {
        phase: "model",
        principal: principal,
        limit: limit,
        searchGeneration: searchGen,
        knowledgeGeneration: firstResult.generation,
        knowledgeRecords: activeKnowledge
      }
    };
  }

  var knowledgeGen = typeof memo.knowledgeGeneration === "string" ? memo.knowledgeGeneration : "";
  var knowledgeRecords = Array.isArray(memo.knowledgeRecords) ? memo.knowledgeRecords : [];

  // Round 4: Verify deterministic synthetic model (0 paid calls) -> Provider port
  if (state.round === 4) {
    var ports4 = ["identity", "search", "knowledge", "model"];
    if (!isPlainObj(firstResult)) {
      return failOut(input, "failed", ports4, "malformed model port result", {
        principal: principal, searchGeneration: searchGen, knowledgeGeneration: knowledgeGen
      });
    }
    if (isFlagSet(firstResult.denied) || isFlagSet(firstResult.revoked)) {
      return failOut(input, "denied", ports4, String(firstResult.reason || "model port denied"), {
        principal: principal, searchGeneration: searchGen, knowledgeGeneration: knowledgeGen
      });
    }
    if (isFlagSet(firstResult.unavailable) || isFlagSet(firstResult.incompatible)) {
      return failOut(input, "unavailable", ports4, String(firstResult.reason || "model port unavailable"), {
        principal: principal, searchGeneration: searchGen, knowledgeGeneration: knowledgeGen
      });
    }
    if (firstResult.paidCalls !== 0) {
      return failOut(input, "denied", ports4, "non-zero paidCalls refused in portable synthetic model port", {
        principal: principal, searchGeneration: searchGen, knowledgeGeneration: knowledgeGen
      });
    }
    if (firstResult.deterministic !== true || typeof firstResult.label !== "string" || !firstResult.label) {
      return failOut(input, "failed", ports4, "model port must return deterministic=true and non-empty label", {
        principal: principal, searchGeneration: searchGen, knowledgeGeneration: knowledgeGen
      });
    }
    var selectedId = null;
    if (firstResult.selectedId !== undefined && firstResult.selectedId !== null) {
      if (typeof firstResult.selectedId !== "string") {
        return failOut(input, "failed", ports4, "model selectedId must be string or null", {
          principal: principal, searchGeneration: searchGen, knowledgeGeneration: knowledgeGen
        });
      }
      selectedId = firstResult.selectedId;
    }
    var modelSummary = {
      modelBinding: input.modelBinding,
      label: firstResult.label,
      selectedId: selectedId,
      calls: 1,
      paidCalls: 0,
      deterministic: true
    };
    return {
      calls: [
        {
          interface: "port.provider.list/1",
          project_id: input.project_id,
          args: {
            namespace: input.namespace,
            providerBinding: input.providerBinding,
            prefix: input.prefix || "",
            limit: limit,
            allowEquivalentFallback: input.allowEquivalentFallback === true
          }
        }
      ],
      memo: {
        phase: "provider",
        principal: principal,
        limit: limit,
        searchGeneration: searchGen,
        knowledgeGeneration: knowledgeGen,
        knowledgeRecords: knowledgeRecords,
        modelSummary: modelSummary
      }
    };
  }

  // Round 5: Verify provider port (C619 fallback + admittedEquivalent guards)
  var ports5 = ["identity", "search", "knowledge", "model", "provider"];
  if (!isPlainObj(firstResult)) {
    return failOut(input, "failed", ports5, "malformed provider port result", {
      principal: principal, searchGeneration: searchGen, knowledgeGeneration: knowledgeGen
    });
  }
  if (isFlagSet(firstResult.unavailable) || isFlagSet(firstResult.incompatible)) {
    return failOut(input, "unavailable", ports5, String(firstResult.reason || "provider unavailable or incompatible"), {
      principal: principal, searchGeneration: searchGen, knowledgeGeneration: knowledgeGen
    });
  }
  if (isFlagSet(firstResult.denied) || isFlagSet(firstResult.revoked)) {
    return failOut(input, "denied", ports5, String(firstResult.reason || "provider binding denied or revoked"), {
      principal: principal, searchGeneration: searchGen, knowledgeGeneration: knowledgeGen
    });
  }
  if (isFlagSet(firstResult.usedEquivalentRoute)) {
    if (input.allowEquivalentFallback !== true) {
      return failOut(input, "denied", ports5, "equivalent route returned while allowEquivalentFallback is false", {
        principal: principal, searchGeneration: searchGen, knowledgeGeneration: knowledgeGen
      });
    }
    if (firstResult.admittedEquivalent !== true || typeof firstResult.equivalentBinding !== "string" || !firstResult.equivalentBinding) {
      return failOut(input, "denied", ports5, "equivalent route must be explicitly admitted with equivalentBinding", {
        principal: principal, searchGeneration: searchGen, knowledgeGeneration: knowledgeGen
      });
    }
  }
  if (!Array.isArray(firstResult.items)) {
    return failOut(input, "failed", ports5, "malformed provider items", {
      principal: principal, searchGeneration: searchGen, knowledgeGeneration: knowledgeGen
    });
  }
  var items = [];
  for (var pi = 0; pi < firstResult.items.length && items.length < limit; pi++) {
    var it = firstResult.items[pi];
    if (!isPlainObj(it) || typeof it.id !== "string" || !it.id || typeof it.label !== "string" || !it.label) {
      return failOut(input, "failed", ports5, "malformed provider item entry", {
        principal: principal, searchGeneration: searchGen, knowledgeGeneration: knowledgeGen
      });
    }
    items.push({ id: it.id, label: it.label });
  }

  var finalOut = {
    status: "ok",
    project_id: input.project_id,
    namespace: input.namespace,
    providerBinding: input.providerBinding,
    modelBinding: input.modelBinding,
    principal: principal,
    portsExercised: ports5,
    searchGeneration: searchGen,
    knowledgeGeneration: knowledgeGen,
    knowledgeRecords: knowledgeRecords,
    modelSummary: memo.modelSummary,
    items: items,
    usedEquivalentRoute: firstResult.usedEquivalentRoute === true
  };
  if (firstResult.usedEquivalentRoute === true) {
    finalOut.equivalentBinding = firstResult.equivalentBinding;
  }
  return { result: finalOut };
}
