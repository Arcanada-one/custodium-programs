# scrutator.hybrid_graph_retrieve

Deterministic Custodium `pure-step/1` QuickJS planner program for single-call hybrid vector + sparse + FTS + bounded 1–2 hop graph retrieval + optional exact neighbor fetch over Scrutator, with deterministic 4-way RRF (`k=60`) score fusion and zero LLM reranker side-effects.

## Dependencies
- `scrutator.search/1` (`read`)
- `scrutator.graph.traverse/1` (`read`)
- `scrutator.fetch/1` (`read`)

## Budgets
- `max_calls`: 8
- `max_rounds`: 4 (up to 4 rounds: search -> optional graph traverse -> optional neighbor fetch -> deterministic 4-way RRF fusion)
- `wall_time_ms`: 45000
- `memory_mib`: 64
- `max_output_bytes`: 1048576
