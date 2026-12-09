# port.contributor.catalog

Read-only `pure-step/1` library package family for Custodium **PORT-01** (portable contributor fixtures).

- **Revisions 1–2 (immutable):** Two-port (`port.identity.whoami/1`, `port.provider.list/1`) portable fixture; revision 2 adds C619 fail-closed contradictory fallback and missing-principal guards.
- **Revision 3:** Five-port (`port.identity.whoami/1`, `port.search.query/1`, `port.knowledge.lookup/1`, `port.model.classify/1`, `port.provider.list/1`) portable contributor suite for `PORT-01-2`/`PORT-01-3`/`PORT-01-4` with explicit `project_id` on every planned call for served `Gateway.execute` dispatch, deterministic zero-paid-call synthetic model accounting, and fail-closed controls for denial, revocation, staleness, and unadmitted equivalent fallback.
