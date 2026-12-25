# mail.tick.open

Read-only `pure-step/1` program: the fixed reads of a mail tick, before the model judges. It writes nothing and marks
nothing read.

Calls: `unread_count`, `peek_direct` (and `get_history` with a long backlog), `task.get`, `comments.list` (the last two only with `task_id`), then one
`get_thread` per thread that an unread letter belongs to, up to `max_threads`.

Reading the answer:

- `cut: true` with `cuts` names what is shortened or left out. `letters_not_shown`, `threads_omitted`,
  `messages_omitted`, `body_cut` and `comments_total` give the amounts.
- Only direct letters are listed. Broadcast and mention counts stand in `unread`; their text is not read
  (`non_direct_unread_not_shown`).
- `letters_source` says where the letters come from (revision 2). `unread`: all unread direct letters, when they fit into
  `limit`. `newest_direct`: there are more unread letters than `limit`; peek gives the oldest first, so the newest direct
  letters are read from the history. Some of them may be read already, and `letters_not_shown` is then the least number
  of unread letters that are not in the answer.
- Revision 1 showed only the oldest unread letters of a long backlog. Do not use it.
- `answered` is `true` or `false` when the letter's thread was read and `null` when it was not (a letter that starts
  a thread, or a thread over `max_threads`). `null` is not `false`; `mail.tick.close` checks each reply itself.
- A refused or failed call ends the whole invocation; there is no partial answer. Call the operations directly then.
