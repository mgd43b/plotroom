---
title: "Keep capability failures visible until the affected read recovers"
type: bugfix
ticket: '109'
created: '2026-12-19'
status: built
baseline_revision: '17c073f8c0c9045096f325c13e447a956b4f2b1b'
route: oneshot
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context: ['AGENTS.md', '_bmad-output/backlog/bug-keep-capability-failures-visible-until-the-affected-read-recovers.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem** — Refs #538. A healthy batch hides missing fields on other PRs. Generic REST errors suggest a version mismatch without evidence.

**Approach** — Track missing scale fields by PR until a complete summary for that PR passes validation, even after regrouping. Report ambiguous 400 and 410 responses by status. Preserve rate, authentication, freshness and gate behavior. Keep provider data out of diagnostics.

</frozen-after-approval>

## Implementation Notes

The existing scale validator can decide recovery without a new query or schema. Use `adapters/github/read.py` to separate batch errors from alias failures, `scale.py` to record the result after validation and `enterprise.py` to forget only a recovered scope. Document in `docs/features.md`.

- Given 150 PRs, when one alias fails and other batches succeed, then retain the diagnosis and refuse only the affected PR. A partial retry cannot clear it.
- Given two failures, when one PR recovers with different neighbors, then keep the other diagnosis until that PR also recovers.
- Given ambiguous 400 and 410 responses, when compared with a conflicting selected version, then only the latter identifies an unsupported version.

The original implementation failed five cases. Scope each filtered alias and missing field separately. Keep the transport scope independent and reject malformed selected-version headers without calling them a proven mismatch.

## Plan Change Log

## Review Triage Log

- Medium, patched. Check review fields and the association connection before clearing a diagnostic. A missing association refused the gate even with a valid basic summary.
- Low, patched. Parse the selected date and reject impossible calendar dates.
- Medium, patched. Track failures by open PR separately from the 512-entry resource cache. Exercise 513 unrelated failures and subset retries.
- Medium, patched. Keep complete data beside an explicit alias error. Omit the field only on a silent retry.
- Extended coverage to missing repositories and errors without paths. The focused suite passed 105 cases.

- Combined adversarial review. Preserve the field diagnosis alongside transport failures. Handle incomplete connections, thread fields, malformed review times, malformed envelopes and standalone HTTP responses. Exercise pathless errors with complete data, individual review fields, subset recovery and PR closure. Closed PRs leave the active failure set.

- Medium, patched after PR review. The new cases for oversized responses, invalid JSON and repository mismatch all reported a field failure. Narrow the batch diagnosis to malformed GraphQL structure and unscoped field errors. All three unusable replies still supply no evidence.

## Verification

- `uv run --frozen python -m pytest -q tests/test_github_ghes.py tests/test_github_scale.py`
- Run Ruff, Pyright, dependency checks and the isolated regression suite before opening the PR.
