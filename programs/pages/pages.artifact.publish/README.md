# pages.artifact.publish

Pure-step Custodium program that publishes a private-by-default static HTML/CSS
artifact to Pages Arcana (`https://arcanada.page`, `pages.create/1`) and
optionally enables a revocable unlisted share link (`pages.share/1`, rendered
at `https://arcanada.page/<8-char-base62>` inside an opaque-origin CSP sandbox).
