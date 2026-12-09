# data.records.query

Bounded, read-only named database `SELECT` and bounded `LEFT JOIN` query family (`DATA-01`).

## Revisions

- **Revision `1` (`0.1.0`):** Pure-step planner dispatching a single allowlisted `db.records.select/1` or `db.records.join/1` call to the caller-selected `project_id`. Never accepts caller SQL, DSNs, file paths, or tenant/identity overrides; rejects mutually exclusive `offset` and `cursor`; requires `read_only_enforced === true` on the host release receipt; preserves unmatched `LEFT JOIN` `null` fields and ordered duplicate-key multiplicity verbatim.

## Contracts

- Required interfaces: `db.records.select/1`, `db.records.join/1`
- Effects: `read` (`max_risk_class: "read"`)
- Budgets: `max_calls: 1`, `wall_time_ms: 5000`, `memory_mib: 32`, `max_output_bytes: 131072`
