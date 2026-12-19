---
title: "Preserve the board when capability details exceed its budget"
type: bugfix
ticket: '110'
created: '2026-12-19'
status: built
baseline_revision: '276c05b614d93ba978e916a506a3610a5b13521d'
route: oneshot
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context: ['AGENTS.md', '_bmad-output/backlog/bug-preserve-the-board-when-capability-details-exceed-its-budget.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem** — Refs #539. Ten missing GHES endpoints can push even an empty board over the 256-token minimum.

**Approach** — Keep counts, freshness and availability, reserve the first lane identity and report the number of failed operations with an omission flag when details exceed the budget. Preserve the original report when it fits. Do not change polling, the gate or default settings.

</frozen-after-approval>

## Implementation Notes

This change fits in the existing rendering path. In `core/snapshot.py` use `_fits` on the complete success envelope before allocating optional detail. Reserve the outgoing offset, including digit changes. Keep omitted capability details out of the source object and document the compact representation in `docs/features.md`.

- Given the observer with ten 404s, when `tests/test_snapshot.py` renders 150 open PRs at 256 tokens, then both the empty and active boards fit and preserve all counts.
- Given multiple lanes, when following offsets, then each page fits, advances and lists each identity once.
- Given the same report, when the budget is roomy, then every original diagnosis remains available without a warning.

All three minimum-budget cases returned unavailable before compaction. Reserve one lane through the failing-read and poll allocations. For GHES, omit the outgoing offset on the final lane so an exact fit preserves the full report.

## Plan Change Log

## Review Triage Log

- Medium, patched. Retry a short deploy freeze reason with the compact report. Check the unavailable flag and error alongside it.
- Low, patched. Document the startup setting and how restart clears diagnostics. The tool has no per-call budget argument.
- All 17 focused cases passed. A separate fixture with short lanes rendered 23 identities over six pages of 229 to 253 tokens.

- Combined adversarial review. Include a real poll report, rate hold, webhook timestamp and trigger counts in the paging case. The first lane must survive even when the compact poll cannot fit beside it.

## Verification

- `uv run --frozen python -m pytest -q tests/test_snapshot.py tests/test_github_scale_work.py`
- Run Ruff, Pyright, dependency checks and the isolated regression suite before opening the PR.
