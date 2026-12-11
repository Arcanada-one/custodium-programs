# cubrim.benchmark.get_overall_standings

Read-only `pure-step/1` program for the published Cubrim world-benchmark overall standings (contract: Cubrim-SWE producer proposal, contract revision 2).

- **Revision `1` (`0.1.0`):** Plans one call to `cubrim.benchmark.world_snapshot/1` on project `cubrim`, validates the returned snapshot strictly, ranks `aggregate_overall` ascending (ties keep `archiver_order`), and returns at most 20 rows (`rank`, `archiver`, `aggregate_ratio`) and at most 4096 UTF-8 bytes. The output carries `complete`: `false` when rows were dropped to fit the 4096-byte bound, `true` otherwise (a smaller `limit` alone does not change it). Input is only `limit` (1-20, default 10). An invalid upstream shape makes the program fail; it never returns an empty success. Unmeasured (`null`) archivers are not ranked.

## Host side (not in this repository)

The interface `cubrim.benchmark.world_snapshot/1` is served by a host operation of project `cubrim` that reads `GET https://cubrim.com/api/world-benchmark` (public, no credential, exact HTTP 200, read cap 1 MiB, timeout, no retry), projects only `task`, `generated`, `code_sha`, `corpora`, `archiver_order`, `aggregate_overall`, and declares the caller capability `cubrim.benchmark.read`. The program cannot grant or check that capability; the Gateway refuses a caller without it before any upstream request.

## Claim limits

The standings are a dated published benchmark, not a live measurement. Consumers must show `generated` and `code_sha` beside any figure. `code_sha` is the leading 40 hex characters of the upstream value (`<40hex>+tag:...+cli-sha256:...`); if they are not 40 lowercase hex the program fails rather than invent a value. Archiver `settings` are not projected.

## Contracts

- Required interface: `cubrim.benchmark.world_snapshot/1`
- Effects: `read` (`max_risk_class: "read"`)
- Budgets: `max_calls: 1`, `wall_time_ms: 5000`, `memory_mib: 32`, `max_output_bytes: 4096`
