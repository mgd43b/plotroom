---
title: "Identify rejected GitHub deployment status values"
type: bugfix
ticket: '115'
created: '2026-12-19'
status: built
baseline_revision: 'bd5e2ff6430e1c8e11f3cf8f4d26b531a93d5d10'
route: oneshot
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick]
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

The diagnostic-only commit preceded the state changes. Both enum replays failed against it. Record WAITING as unfinished for GitHub only, ignore the three deployment-only values, and keep following the deployment when its newest row cannot be used. The older rows retain their original IDs and finished flags. See the references and handling table in `docs/features.md`.

## Plan Change Log

## Review Triage Log

- High, patched. Redact the request credential even if a short token is embedded in an otherwise safe state. Tests cover exact and embedded echoes.
- Medium, patched. Retain project metadata for existing validation errors. Value-specific warnings carry only the sanitized token and count.
- All 13 focused cases passed. No live status data was read.

- Combined adversarial review. Detect embedded credential markers, separate the state count limit from malformed-row reasons and verify structured warnings omit project metadata. Exercise the worker command on both transports and scheduled follow-up after restart for ignored and unknown states. Limit the follow-up documentation to scheduled polls.

## Verification

- `uv run --frozen python -m pytest -q tests/test_deploy_status.py`
- Run Ruff, Pyright, dependency checks and the isolated regression suite before opening the PR.
