// Custodium pure-step/1 program: port.contributor.catalog r2 (QuickJS host ABI)
// Portable contributor fixture exercising identity + provider ports (PORT-01).
// No private Arcanada infrastructure or credentials; fails closed on malformed/revoked/unavailable responses,
// missing principal memo, or contradictory usedEquivalentRoute when allowEquivalentFallback is false.
function isFlagSet(val) {
  return val !== undefined && val !== null && val !== false;
}

function step(input, state) {
  var limit = input.limit || 20;

  if (!state || state.round === 0) {
    return {
      calls: [
        {
          interface: "port.identity.whoami/1",
          args: { namespace: input.namespace }
        }
      ],
      memo: { phase: "identified", limit: limit }
    };
  }

  if (state.round === 1) {
    var idRes = state.results && Array.isArray(state.results) ? state.results[0] : null;
    if (!idRes || typeof idRes !== "object" || Array.isArray(idRes)) {
      return {
        result: {
          status: "failed",
          namespace: input.namespace,
          providerBinding: input.providerBinding,
          items: [],
          usedEquivalentRoute: false,
          reason: "malformed identity port result"
        }
      };
    }
    if (isFlagSet(idRes.denied) || isFlagSet(idRes.revoked) || typeof idRes.principal !== "string" || !idRes.principal) {
      return {
        result: {
          status: "denied",
          namespace: input.namespace,
          providerBinding: input.providerBinding,
          items: [],
          usedEquivalentRoute: false,
          reason: String(idRes.reason || "identity port denied or revoked")
        }
      };
    }
    return {
      calls: [
        {
          interface: "port.provider.list/1",
          args: {
            namespace: input.namespace,
            providerBinding: input.providerBinding,
            prefix: input.prefix || "",
            limit: limit,
            allowEquivalentFallback: input.allowEquivalentFallback === true
          }
        }
      ],
      memo: { phase: "listed", principal: idRes.principal, limit: limit }
    };
  }

  var principal = state.memo && typeof state.memo.principal === "string" ? state.memo.principal : "";
  if (!principal) {
    return {
      result: {
        status: "denied",
        namespace: input.namespace,
        providerBinding: input.providerBinding,
        items: [],
        usedEquivalentRoute: false,
        reason: "missing principal in step state"
      }
    };
  }

  var res = state.results && Array.isArray(state.results) ? state.results[0] : null;
  if (!res || typeof res !== "object" || Array.isArray(res)) {
    return {
      result: {
        status: "failed",
        namespace: input.namespace,
        providerBinding: input.providerBinding,
        principal: principal,
        items: [],
        usedEquivalentRoute: false,
        reason: "malformed provider port result"
      }
    };
  }
  if (isFlagSet(res.unavailable) || isFlagSet(res.incompatible)) {
    return {
      result: {
        status: "unavailable",
        namespace: input.namespace,
        providerBinding: input.providerBinding,
        principal: principal,
        items: [],
        usedEquivalentRoute: false,
        reason: String(res.reason || "provider unavailable or incompatible")
      }
    };
  }
  if (isFlagSet(res.denied) || isFlagSet(res.revoked)) {
    return {
      result: {
        status: "denied",
        namespace: input.namespace,
        providerBinding: input.providerBinding,
        principal: principal,
        items: [],
        usedEquivalentRoute: false,
        reason: String(res.reason || "provider binding denied or revoked")
      }
    };
  }
  if (isFlagSet(res.usedEquivalentRoute) && input.allowEquivalentFallback !== true) {
    return {
      result: {
        status: "denied",
        namespace: input.namespace,
        providerBinding: input.providerBinding,
        principal: principal,
        items: [],
        usedEquivalentRoute: false,
        reason: "equivalent route returned while allowEquivalentFallback is false"
      }
    };
  }
  if (!Array.isArray(res.items)) {
    return {
      result: {
        status: "failed",
        namespace: input.namespace,
        providerBinding: input.providerBinding,
        principal: principal,
        items: [],
        usedEquivalentRoute: false,
        reason: "malformed provider items"
      }
    };
  }

  var items = [];
  for (var i = 0; i < res.items.length && items.length < limit; i++) {
    var it = res.items[i];
    if (!it || typeof it !== "object" || typeof it.id !== "string" || !it.id || typeof it.label !== "string" || !it.label) {
      return {
        result: {
          status: "failed",
          namespace: input.namespace,
          providerBinding: input.providerBinding,
          principal: principal,
          items: [],
          usedEquivalentRoute: false,
          reason: "malformed provider item entry"
        }
      };
    }
    items.push({ id: it.id, label: it.label });
  }

  return {
    result: {
      status: "ok",
      namespace: input.namespace,
      providerBinding: input.providerBinding,
      principal: principal,
      items: items,
      usedEquivalentRoute: res.usedEquivalentRoute === true
    }
  };
}
