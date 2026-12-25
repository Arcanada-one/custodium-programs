# scrutator.ingest_book_package

Deterministic Custodium `pure-step/1` QuickJS planner program that ingests a bounded `book-package/2` slice (manifest metadata, chapter/page markdown slices, `objects.jsonl` batch, `relations.jsonl` batch) into Scrutator and verifies readback via `scrutator.chunks.list/1` in a single governed `custodium.execute` invocation.

Revision 5 adds three optional inputs: `chunker` and `expected_chunks` (both or neither) and `supplier` (1-128 characters, the sender's own statement, not verified). It depends on `scrutator.book_package.ingest/3`; revision 4 keeps `ingest/2`.

Revision 5 also accepts what the book loader sends: null where the service model says Optional, `page_end`, `text_language`, `generation`, `kc2_admission` and `semantic_facets` on objects, `relation_id`, `generation`, `kc2_admission` and `properties` on relations. The service ignores `text_language`, `relation_id`, `generation`, `kc2_admission` and `semantic_facets`. Unknown row fields are refused.

## Dependencies
- `scrutator.book_package.ingest/1` (`write_reversible`)
- `scrutator.chunks.list/1` (`read`)

## Budgets
- `max_calls`: 12
- `max_rounds`: 6 (3 rounds used: ingest -> readback -> verified summary)
- `wall_time_ms`: 180000
- `memory_mib`: 64
- `max_output_bytes`: 262144
