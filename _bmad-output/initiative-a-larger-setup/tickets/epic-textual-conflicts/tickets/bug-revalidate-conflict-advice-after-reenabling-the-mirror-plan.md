---
title: "Revalidate conflict advice after reenabling the mirror"
type: bugfix
ticket: 107
created: '2026-12-19'
status: built
baseline_revision: '17c073f8c0c9045096f325c13e447a956b4f2b1b'
route: oneshot
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick, adversarial]
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

When a mirror returns, validate cached comparisons against current heads and the default
branch before serving advice, even when the train feed is unchanged. A missing result
stays unknown. Retain exact comparisons, read-only Git access, gate rules and the off default.

- Given a pin moved while disabled, when the ledger opens, then gate detail, next and
  assignment must not use the old answer.
- Given either direction of a collision change, when the mirror catches up, then all three
  surfaces agree and unchanged pairs require no work. Include the empty feed reproduction
  and an unrelated active train. Discard late answers for earlier pins.
- Given a delivered landing, when the mirror returns and the landing replays after restart,
  then the original receipt prevents another prompt.

</frozen-after-approval>

## Implementation Notes

A single startup invalidation can reuse the existing writer reconciliation after train
publication. Exercise it with the temporary board and mirror in tests/test_trains.py.

All six restart cases first returned stale clean or conflict verdicts. Ledger.initialize_overlaps
now requests reconciliation through UnitOfWork.invalidate_conflicts. The existing pruning
logic runs after train publication. No cache reset or schema change is needed. Extended
the queue receipt replay through a disabled interval, tested late publication with two
monitors in tests/test_conflicts.py and documented startup behavior in docs/features.md.

## Plan Change Log

## Review Triage Log

One high finding patched. A retried lane_start echoed stale receipt advice. Both tip
directions failed on replay. Return the original assignment with the current warning,
leaving stored evidence intact. Added direct receipt checks across the disabled interval.

Adversarial review found one more medium replay issue. With the mirror disabled, an
old receipt could still return its stored warnings. The regression failed on restart.
Always strip receipt advice and attach live warnings only with the mirror enabled.

## Verification

- `uv run --frozen python -m pytest -q tests/test_trains.py tests/test_conflicts.py` should pass.
