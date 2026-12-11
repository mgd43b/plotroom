---
title: 'Read merges that wait for their outside-merge review first'
type: bugfix
ticket: '84'
created: '2026-12-11'
status: built
baseline_revision: '6637161d839613eb3f29396c3c05750346dcb7a7'
route: oneshot
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick]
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
  like any other waiting merge, and the held pass leaves it out, so its review does not depend on that backlog.
- A merge read past its deadline that still waits goes last: the reviews have ended (`controller_merges` turned on, or
  `ci_workflow` removed), and only they empty the queue.
- Limits kept on purpose. The budget is two reads a poll, so a burst of more than about 12 outside merges at 600 s
  can still leave some `unreadable`, and a poll with two or more new merges reads no old PR. A merge whose read failed
  is not read again in a poll that has a new merge to read.
- `tests/test_waiting_merge_reads.py`: the end-to-end test drives the real pollers and SQLite store with 130 old PRs
  at 60 s and 20 at 600 s. On main's `src` both cases end `['unreadable']` (after 59 and 5 polls); with the fix both
  are `['checks_failed']` on the first poll after the merge commit is known. It also checks that every poll
  reads exactly two closed or merged PRs, the waiting merge included. The selection tests run against both stores.

## Review Triage Log

Quick lens, pass 1: 2 medium, 3 low. The lens ran in a fresh subagent.
- medium, patch: with a new merge and an unreadable one in every poll, the history got no read, against criterion 3.
  A retry now waits for a poll with no first read to make. The test brings a new unreadable merge in every poll.
- medium, patch: the held JUnit pass could record a checks-only read of a waiting merge, which then counted as its
  first read. The held selection now leaves waiting merges out, in both stores.
- low, patch: a queue entry that nothing reviews any longer, after a settings change, kept its priority for good. It
  now goes last once it was read past the deadline.
- low, patch: the end-to-end test counted the old PRs only, so a third read would have passed. It now counts every
  closed or merged PR.
- low, patch: `docs/features.md` said older PRs are always still read. It now names the exception.

## Verification

**Commands:**
- `uv run pytest tests/test_waiting_merge_reads.py tests/test_outside_merge.py tests/test_merged_junit_reads.py tests/test_junit_drain.py tests/test_merge_audit_and_commit_reads.py -q` -- expected: pass
- `uv run pytest -n auto --dist worksteal -q` -- expected: pass
- `uv run ruff check src tests && uv run ruff format --check src tests && uv run pyright` -- expected: clean
