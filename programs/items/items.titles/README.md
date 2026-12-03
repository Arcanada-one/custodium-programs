# items.titles

Collects titles of items in a given state from any project that implements `items.list/1`.

Arguments: `project_id`, `state` (`open` or `closed`), `limit` (1 to 200) and an optional `page_size`. The same revision serves every project; choosing another project or state is an argument, not a new file. It pages until the limit or the end, stops on a repeated cursor and returns `complete: false` with a continuation when the limit truncates the answer.

Revision 1 is derived from the synthetic example program in Custodium Arcana.
