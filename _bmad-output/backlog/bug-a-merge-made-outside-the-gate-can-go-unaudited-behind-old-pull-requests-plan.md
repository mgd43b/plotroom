---
title: 'Read merges that wait for their outside-merge review first'
type: bugfix
ticket: '84'
created: '2026-12-11'
status: in-progress
baseline_revision: '6637161d839613eb3f29396c3c05750346dcb7a7'
route: oneshot
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: []
review_loop_iteration: 0
context: ['AGENTS.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Backlog 84 (#488). A scheduled poll reads two closed or merged PRs in full, never-read ones first. On a
new ledger with no webhook, a merge made outside the gate waits behind the repository's old PRs for the read its
audit needs. The audit gives up after an hour and records `unreadable`, so past about 120 old PRs at 60 s polls, or
about 12 at 600 s, it never says what the merge went past.

**Approach:** Within the same two reads a poll, read the merges that wait to be judged ahead of every other closed or
merged PR, least recently attempted first. A merge that a read since it was queued left waiting shares one slot with
the others like it, so merges that stay unreadable do not stop old PRs from being read. Keep the one-hour deadline,
the budget and the outcomes as they are.

</frozen-after-approval>

## Implementation Notes

Oneshot: about 50 lines in two source files, plus tests and docs.

- `src/plotroom/core/outside_merge.py`: `terminal_targets` holds the rule, and `pending_since` reads when each merge
  was queued. The SQLite store and `tests/fakes.py` both call them, so the two cannot drift apart on the order.
- `src/plotroom/adapters/store_sqlite/github_sql.py`: `WAITING_DETAIL_TARGETS` selects the waiting merges from the
  review queue, not from the `waiting-for-review` mark, which a never-read or unfinished PR does not carry.
  `TERMINAL_DETAIL_TARGETS` leaves them out.
- A waiting merge held for a JUnit read (`waiting-for-junit:`) used to wait for the held pass too. It is now selected
  like any other waiting merge, so its review does not depend on that backlog.
- Limits kept on purpose. The budget is two reads a poll, so a burst of more than about 12 outside merges at 600 s
  can still leave some `unreadable`. A poll with a new merge and one left waiting reads only those two, so the
  history is read in the polls that bring no new merge.
- `tests/test_waiting_merge_reads.py`: the end-to-end test drives the real pollers and SQLite store with 130 old PRs
  at 60 s and 20 at 600 s. On main's `src` both cases end `['unreadable']` (after 59 and 5 polls); with the fix both
  are `['checks_failed']` on the first poll after the merge commit is known. It also checks that no poll reads more
  than two closed PRs. The selection tests run against both stores.

## Verification

**Commands:**
- `uv run pytest tests/test_waiting_merge_reads.py tests/test_outside_merge.py tests/test_merged_junit_reads.py tests/test_junit_drain.py tests/test_merge_audit_and_commit_reads.py -q` -- expected: pass
- `uv run pytest -n auto --dist worksteal -q` -- expected: pass
- `uv run ruff check src tests && uv run ruff format --check src tests && uv run pyright` -- expected: clean
