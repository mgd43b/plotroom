---
title: "Check queue recovery with incomplete member observations"
type: chore
ticket: 112
created: '2026-12-19'
status: built
baseline_revision: '6359532d3842149440be2bb0fb06c337e389e906'
route: oneshot
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick, adversarial]
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

Determine whether a previously admitted train member can become incomplete before unwind.
Use the public pull reader against fixture responses and a temporary ledger. Keep queue
behavior unchanged unless a supported path demonstrates loss. Document evidence in the
ticket Notes.

- Given an admitted member, when a list walk omits it, a later page fails, a detail
  is incomplete, or a ledger upgrades, then check the persisted state before unwind.
- Given an open PR 3, when PR 2 fails the ancestor, then PRs 1, 3 and 4 wait in order,
  the independent train survives and PR 2 gets one hold through restart and replay.
- Given a confirmed closure or synthetic incomplete row, when unwinding, then contrast
  its disposition with a partial read. If partial reads can leave the member incomplete,
  preserve it for review or requeue exactly once after confirmation.

</frozen-after-approval>

## Implementation Notes

The projection writes a complete pull or preserves its predecessor. A focused boundary
test in tests/test_train_recovery.py can check the distinction from incomplete resources
and guard the queue without changing its semantics.

The seven-case regression follows the real poller and the on-demand projection through
temporary ledgers. Only direct injection loses an open member. Changing the projector
to write incomplete rows in a temporary source copy failed the control at its persisted
completeness assertion. Recorded the transition table in the ticket. No queue change.

## Plan Change Log

## Review Triage Log

Two medium test gaps patched. Route a 503 response through file refresh and check the
incomplete resource separately. Check the actual disposition and event order so filtering
a closed pull from the waiting list cannot mask an incorrect queue transition.

The full adversarial review found no further issue with this spike.

## Verification

- `uv run --frozen python -m pytest -q tests/test_train*.py tests/test_migrations.py` should pass.
