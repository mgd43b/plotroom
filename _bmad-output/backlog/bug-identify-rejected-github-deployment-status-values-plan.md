---
title: "Identify rejected GitHub deployment status values"
type: bugfix
ticket: '115'
created: '2026-12-19'
status: in-progress
baseline_revision: 'bd5e2ff6430e1c8e11f3cf8f4d26b531a93d5d10'
route: oneshot
route_source: auto
risk: medium
review: ''
review_source: ''
lenses_ran: []
review_loop_iteration: 0
context: ['AGENTS.md', '_bmad-output/backlog/bug-identify-rejected-github-deployment-status-values.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem** — Refs #544. A generic warning hides which deployment status failed and how often. The live cause in a private consumer repository is unknown.

**Approach** — First isolate a bounded state token and count it per poll. Capture a fixture histogram before changing accepted states. Then use the GitHub REST and GraphQL references to distinguish status rows from deployment states and prove replay preserves valid events. Never expose payloads, credentials, URLs or other row fields.

</frozen-after-approval>

## Implementation Notes

The status parser and existing per-poll rejection counter in `adapters/github/deployments.py` are shared by scheduled and targeted reads. Use `tests/test_deploy_status.py` and a temporary ledger. Preserve `core/reports.py` worker validation and stable event identities. Document the state table in `docs/features.md`.

- Given rejected values with repeats, when both polls finish, then show per-value counts with a bounded fallback for unsafe input.
- Given all REST and GraphQL states, when replayed, then each is accounted for without invalid-row noise and only actual finished status rows can trigger completion.
- Given valid neighbors and a malformed or unknown status, when polling twice, then retain one event per valid identity and keep unknowns diagnosable.

The diagnostic-only replay of `pending, waiting, future_state, waiting, success` and five unsafe values initially logged one count of eight. After adding per-token grouping, each of two polls reported `waiting` twice, `future_state` once and five redactions. Both valid neighbors appeared once. This confirms the fixture rejection only. The live value remains unknown.

## Plan Change Log

## Review Triage Log

## Verification

- `uv run --frozen python -m pytest -q tests/test_deploy_status.py`
- Run Ruff, Pyright, dependency checks and the isolated regression suite before opening the PR.
