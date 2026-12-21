# scrutator.ingest_book_package

Deterministic Custodium `pure-step/1` QuickJS planner program that ingests a bounded `book-package/2` slice (manifest metadata, chapter/page markdown slices, `objects.jsonl` batch, `relations.jsonl` batch) into Scrutator and verifies readback via `scrutator.chunks.list/1` in a single governed `custodium.execute` invocation.

## Dependencies
- `scrutator.book_package.ingest/1` (`write_reversible`)
- `scrutator.chunks.list/1` (`read`)

## Budgets
- `max_calls`: 12
- `max_rounds`: 6 (3 rounds used: ingest -> readback -> verified summary)
- `wall_time_ms`: 180000
- `memory_mib`: 64
- `max_output_bytes`: 262144
