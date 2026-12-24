# Custodium Programs

A portable, source-only library of deterministic programs for [Custodium Arcana](https://github.com/Arcanada-one/custodium-arcana) Code Mode.

A program composes a finite set of admitted typed operations into one reusable, parameterized method: for example, "list item titles in a given state from any project that implements `items.list/1`". A consumer reaches it through Custodium's three MCP tools, `custodium.search`, `custodium.describe` and `custodium.execute`. This library adds no tool.

**Status: bootstrap.** The repository holds one example package, the packaging schema and a local validator. Nothing here is imported into a Custodium catalogue automatically, and merging source does not activate anything. Import, admission and runtime evidence are separate steps owned by the deployment that runs Custodium.

## What belongs here

- Program source, typed input/output schemas and declared effects.
- Synthetic fixtures: valid and invalid parameter sets, no live data.
- Packaging and lifecycle schemas, documentation and provenance.

Credentials, live arguments or results, customer mail, invocation journals, database dumps and binaries do not belong here.

## Rules for a program

- **Parameters, not copies.** A new project, recipient, filter, date range or limit is an argument. Do not add a source file per account, folder or date.
- **Pure planning.** The `pure-step/1` profile: `step(input, state)` returns a finite call plan with a memo, or a final result. Only the host dispatches calls. A program never receives credentials, network, files, clocks or randomness.
- **Declared dependencies only.** A planned call may name only a declared interface, operation or program. Current authorization is checked by the host for every call and every result release; a source file cannot grant anything.
- **Honest completeness.** Paging has a total budget and repeated-cursor detection. A truncated answer says `complete: false` and returns a continuation.
- **Bounded inputs.** Input schemas are objects with `additionalProperties: false`. A caller-chosen URL, SQL text, header or expression is never a parameter.

## Layout

| Path | Purpose |
| --- | --- |
| `schemas/library-package/v1.schema.json` | Packaging record for one immutable program revision |
| `schemas/lifecycle-event/v1.schema.json` | Monotonic lifecycle record (draft, qualified, active, deprecated, archived, revoked) |
| `programs/<domain>/<family>/revisions/<revision>/` | Immutable package: `manifest.json`, source and schemas |
| `programs/<domain>/<family>/README.md` | Family explanation, outside the immutable closure |
| `fixtures/<family>/<revision>/cases.json` | Synthetic valid and invalid parameter sets |
| `tools/validate.py` | Local validator; `tests/` checks that it refuses each kind of defect |

A revision is immutable: any byte change inside its closure is a new revision. The package record lists every file with its SHA-256 and size; it does not hash itself. A release digest and build commit belong in an external release record.

## Validate

```sh
python3 -m pip install jsonschema pytest
python3 tools/validate.py
python3 -m pytest -q tests
```

`validate.py` checks each package against the schema, matches directory names, verifies that the source closure lists every regular file once and is unaltered (repeated paths, unlisted files at any depth and symbolic links are refused), requires a closed input schema, holds both schemas to the shared schema policy (`tools/schema_policy.py`: JSON Schema 2020-12 only, in every subschema and reference target; every `$ref`/`$dynamicRef` resolves inside the schema file; nothing is fetched from a file or the network; the same body and `tests/schema_vectors.json` are in custodium-arcana), rejects selected lexical forms of forbidden constructs in the entrypoint (module loading, network, eval, host access, timers, ambient clock or randomness), and confirms that the synthetic cases are accepted or rejected as declared. It is a static lint, not a sandbox, not a capability-confinement proof and not admission: computed property access, for example, is not detected.

## Lifecycle

Archival removes a revision from ordinary new selection while keeping what existing recovery and audit need. Revocation blocks execution under current policy. Restoring old bytes never restores an old permission.

## About

Custodium Programs is a project of the Laboratory of Autonomous Systems and Technologies (LAST), Arcanada: <https://arcanada.ai/en/>. Contact: mail@arcanada.ai.

Project page: <https://arcanada.ai/en/ecosystem/custodium-arcana>.

## Licence

MIT, as Custodium Arcana. See [LICENSE](LICENSE) and [CONTRIBUTING](CONTRIBUTING.md).
