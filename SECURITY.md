# Security policy

## Supported scope

Custodium Programs is a source library at bootstrap stage. No release is supported yet. Passing the local validator is a static check; it does not make a program safe to run and does not admit it anywhere.

## Reporting a vulnerability

Send a confidential report to **security@arcanada.ai**. Do not publish credential values, private endpoints, affected users' data or exploit details in a public issue. Provide a minimal synthetic reproducer, the affected revision, expected and observed behaviour, and a way to contact you.

The laboratory's policy targets acknowledgement within 72 hours and triage within seven days. Remediation targets are 90 days for high or critical findings, 180 days for medium findings, and best effort for low findings. Coordinated public disclosure is targeted within 14 days after a fix or 120 days after the report, whichever comes first.

## Design invariants

Programs receive no credentials and no unconstrained I/O; only the host dispatches calls, under current authorization for every call and result release. A program's source cannot grant rights, and restoring an old revision never restores an old permission.
