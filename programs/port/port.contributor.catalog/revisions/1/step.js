/**
 * Custodium pure-step/1 program: port.contributor.catalog
 * Portable contributor fixture exercising identity + provider ports (PORT-01).
 * No private Arcanada infrastructure or credentials; refuses unauthorized fallback.
 */
export function step(input, state) {
  const phase = state && state.phase ? state.phase : "init";
  const limit = input.limit || 20;

  if (phase === "init") {
    return {
      kind: "call",
      memo: { phase: "identified", limit: limit },
      calls: [
        {
          id: "whoami",
          ref: "port.identity.whoami/1",
          input: { namespace: input.namespace }
        }
      ]
    };
  }

  if (phase === "identified") {
    const idRes = state.results && state.results.whoami;
    if (!idRes || idRes.denied === true || idRes.revoked === true || !idRes.principal) {
      return {
        kind: "done",
        output: {
          status: "denied",
          namespace: input.namespace,
          providerBinding: input.providerBinding,
          items: [],
          usedEquivalentRoute: false,
          reason: (idRes && idRes.reason) || "identity port denied or revoked"
        }
      };
    }
    return {
      kind: "call",
      memo: { phase: "listed", principal: String(idRes.principal), limit: limit },
      calls: [
        {
          id: "list_items",
          ref: "port.provider.list/1",
          input: {
            namespace: input.namespace,
            providerBinding: input.providerBinding,
            prefix: input.prefix || "",
            limit: limit,
            allowEquivalentFallback: input.allowEquivalentFallback === true
          }
        }
      ]
    };
  }

  if (phase === "listed") {
    const principal = (state.memo && state.memo.principal) || "";
    const res = state.results && state.results.list_items;
    if (!res || res.unavailable === true || res.incompatible === true) {
      return {
        kind: "done",
        output: {
          status: "unavailable",
          namespace: input.namespace,
          providerBinding: input.providerBinding,
          principal: principal,
          items: [],
          usedEquivalentRoute: false,
          reason: (res && res.reason) || "provider unavailable or incompatible"
        }
      };
    }
    if (res.denied === true || res.revoked === true) {
      return {
        kind: "done",
        output: {
          status: "denied",
          namespace: input.namespace,
          providerBinding: input.providerBinding,
          principal: principal,
          items: [],
          usedEquivalentRoute: false,
          reason: res.reason || "provider binding denied or revoked"
        }
      };
    }
    const rawItems = Array.isArray(res.items) ? res.items : [];
    const items = [];
    for (let i = 0; i < rawItems.length && items.length < limit; i++) {
      const it = rawItems[i];
      if (it && it.id && it.label) {
        items.push({ id: String(it.id), label: String(it.label) });
      }
    }
    return {
      kind: "done",
      output: {
        status: "ok",
        namespace: input.namespace,
        providerBinding: input.providerBinding,
        principal: principal,
        items: items,
        usedEquivalentRoute: res.usedEquivalentRoute === true
      }
    };
  }

  return {
    kind: "done",
    output: {
      status: "failed",
      namespace: input.namespace,
      providerBinding: input.providerBinding,
      items: [],
      usedEquivalentRoute: false,
      reason: "unknown phase"
    }
  };
}
