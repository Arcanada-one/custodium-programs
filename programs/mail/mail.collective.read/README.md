# mail.collective.read

Read-only `pure-step/1` library package for Custodium **MAIL-01** (Collective mailbox bounded reads).

Covers `list` (`GET /api/messages`), `unread_peek` (`GET /api/messages/unread` with trusted host `fixed_query: {"peek": "true"}`), `get` (`GET /api/messages/{id}`), and `thread` (`GET /api/threads/{id}`):

- Strict positive `limit` (`1..100`) — never inherits producer `0 -> 50` coercion.
- Closed input schema rejects caller `peek`, `agent`, or unknown identity/URL parameters.
- Honest completeness: `unread_peek` reports `complete: (count === remaining)` with `continuationSupported: false` and `nextBeforeId: null` (never invents an unread cursor); `list` reports `complete: (count < limit)` with `nextBeforeId` set to the minimum returned id on a full page.
