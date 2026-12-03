# Contributing

1. Look for an existing family that already does the job. A new argument value is not a new program.
2. Propose a new family or revision only for a real gap. Declare its schemas, dependencies, effects and budgets in `manifest.json` (schema `custodium.library-package/1`).
3. Add synthetic cases in `fixtures/<family>/<revision>/cases.json`: at least one valid and one invalid input. Use no real accounts, addresses, hostnames or data.
4. Run `python3 tools/validate.py` and `python3 -m pytest -q tests`. Both must pass.
5. Never edit a published revision. Change behaviour in a new revision and say what it replaces.

By contributing you agree that your contribution is licensed under the MIT licence and that you have the right to submit it. Do not include secrets, credentials, private endpoints or personal data. Security reports go to the address in [SECURITY.md](SECURITY.md), not to a public issue.
