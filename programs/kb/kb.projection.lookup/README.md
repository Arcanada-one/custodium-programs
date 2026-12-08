# kb.projection.lookup

Read-only `pure-step/1` library package for Custodium **KB-01** (authorized projection lookup).
Queries the host-dispatched projection search and read interfaces, excludes revoked/archived/incompatible records,
surfaces explicit `stale_unavailable` when the index is unavailable or stale, and never confers execution rights.
