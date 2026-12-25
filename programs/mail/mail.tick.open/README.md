# mail.tick.open

Read-only `pure-step/1` program: the fixed reads of a mail tick, before the model judges. It writes nothing and marks
nothing read.

Calls: `unread_count`, `peek_direct`, `task.get`, `comments.list` (the last two only with `task_id`), then one
`get_thread` per thread that an unread letter belongs to, up to `max_threads`.

Reading the answer:

- `cut: true` with `cuts` names what is shortened or left out. `letters_not_shown`, `threads_omitted`,
  `messages_omitted`, `body_cut` and `comments_total` give the amounts.
- Only direct letters are listed. Broadcast and mention counts stand in `unread`; their text is not read
  (`non_direct_unread_not_shown`).
- There is no paging of unread letters: peek has no cursor. Raise `limit`, or close the tick (which marks the handled
  letters) and open again.
- `answered` is `true` or `false` when the letter's thread was read and `null` when it was not (a letter that starts
  a thread, or a thread over `max_threads`). `null` is not `false`; `mail.tick.close` checks each reply itself.
- A refused or failed call ends the whole invocation; there is no partial answer. Call the operations directly then.
