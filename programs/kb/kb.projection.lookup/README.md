# kb.projection.lookup

Read-only `pure-step/1` library package family for Custodium **KB-01** (authorized projection lookup).

- **Revision 1 (immutable):** Initial lookup contract over `kb.projection.search/1` excluding revoked/archived/incompatible records and surfacing `stale_unavailable`.
- **Revision 2:** Adds required `project_id` to the closed Draft 2020-12 input schema and forwards `project_id` on the planned `kb.projection.search/1` call for served `Gateway.execute` dispatch, plus strict fail-closed validation of `kind`/`visibility` enums while preserving `admitted_for_execution: false` on every record.
