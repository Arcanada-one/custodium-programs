# mail.tick.close

`pure-step/1` program with write effects: the fixed writes of a mail tick. The model supplies every text.

Order: read each answered letter's thread, the caller's mailbox name and the card comments; send the replies; add the card comment; mark the
letters in `mark_handled` handled. **The last step marks them read.** Without `mark_handled` nothing is marked, and the
same letters appear again at the next tick.

The recipient and channel of a reply are taken from the letter it answers; the caller cannot name them.

## Repeating a run

- Same `idempotency_key` and same arguments: the host returns the stored invocation and dispatches nothing. After a
  failed run that stored answer stays failed; it does not retry.
- State `outcome_unknown`: use `mode=resume` or the same key. The host repeats the unknown write under the same target
  key.
- New key: the program reads first. A reply is skipped when the thread already holds a reply of the caller to that
  letter: `already_sent` for the same text, `already_answered` for another. To add to an earlier answer, send it with
  `send_message` directly. The comment is skipped when the newest 100 comments hold the same text; an older copy is not
  seen.
- A newly worded comment is a new comment. Two runs at the same moment can both send.

## After a refusal

The invocation fails at the first refused call and nothing after it is sent. `effects.applied` lists what was done by
call position. Run again with a new key: delivered replies are skipped.

`in_reply_to` names the letter being answered, not one of your own messages.

## Admission

This package declares write effects. The library importer of the runtime accepts read effects only (checked in
`custodium-arcana` main, `custodium/library_import.py`), so it cannot be imported through that path today.
