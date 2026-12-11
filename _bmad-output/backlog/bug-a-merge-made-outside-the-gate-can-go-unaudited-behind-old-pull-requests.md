---
id: 84
type: bug
title: "A merge made outside the gate can go unaudited behind old pull requests"
parent: none
covers: []
after: []
assignee: ""
refined: true
hitl: false
risk: medium
severity: P2
tracker_id: "488"
remote: "https://github.com/mgd43b/plotroom/issues/488"
tracker_status: backlog
---

# A merge made outside the gate can go unaudited behind old pull requests

## Description

Plotroom audits each merge made outside its gate: it reads the pull request's checks, commit statuses and review threads after the merge, then records whether the merge went past something. With no webhook, a scheduled poll does that read, and a poll reads only two closed or merged pull requests, never-read ones first. On a new ledger the merge waits behind the repository's whole history. The audit gives up after one hour and records `unreadable`, so on a repository with enough old pull requests the audit never says what the merge went past. A person is asked to look by hand instead.

A merge that waits to be audited should be read ahead of old pull requests, so its verdict arrives within a poll or two whatever the length of the history.

## Reproduction

1. Start a daemon on a new ledger, with no webhook, for a repository with many closed or merged pull requests.
2. While the daemon still reads that history, merge an open pull request outside the gate, with a failed check on its head.
3. Wait for the audit.

Actual: the merge is read only when it reaches the front of the queue. Past one hour the audit records `unreadable`: "the checks have not been read since the merge". By the arithmetic of two reads a poll, that takes about 120 old pull requests at `poll_seconds = 60`, and about 12 at `poll_seconds = 600`.

Expected: `checks_failed`, naming the check, within a poll or two.

Seen live, for the delay only: on 0.8.1 with 25 closed or merged pull requests and 60 s polls, one audit took about 10 minutes (the notes of the verification comment under References). Nobody has seen it pass the deadline live. That part is read from the code at `c269924`, and criterion 5 asks for a test that shows it.

## Cause Hypothesis

A poll picks its two closed or merged pull requests by when each was last read, never-read ones first. The order does not know which merges wait for an audit, so the deadline can end before their turn.

## Acceptance Criteria

1. **A waiting merge is read ahead of old pull requests**
   **Given** a repository with more unread closed or merged pull requests than polls can read in an hour, and no webhook
   **When** a pull request is merged outside the gate past a failed check
   **Then** the audit records `checks_failed`, naming the check, within two polls of the merge commit being known
   **And** this holds at `poll_seconds = 60` and at `poll_seconds = 600`.
2. **Waiting merges do not starve each other**
   **Given** more waiting merges than one poll reads, one of which stays unreadable
   **When** the polls run
   **Then** each of the others is read in turn, and the unreadable one does not delay them by more than its own turn.
3. **Other closed pull requests still drain**
   **Given** merges that stay unreadable for as long as they wait, with new ones arriving
   **When** the polls run
   **Then** other closed or merged pull requests are still read, and the history drains in the end.
4. **A poll costs no more**
   **Given** the same repository before and after the change
   **When** a scheduled poll runs
   **Then** it reads at most as many closed or merged pull requests as before.
5. **Tests cover the condition found and fixed**
   **Given** the test suite
   **When** it runs
   **Then** a test that records `unreadable` past the deadline on the defect, and the real verdict on the fix, covers the reproduction at both poll intervals
   **And** tests cover criteria 2 to 4.
6. **Or: no change is needed, with proof**
   **Given** the reproduction
   **When** it is run on the current code
   **Then** the expected behavior already holds, with the evidence recorded in Notes; this supersedes 1 to 5

## Boundaries

- Must not change: the one-hour deadline, what each audit outcome means, and how many pull requests a poll reads.
- Must not change: a merge reported by a webhook is audited by the poll the delivery wakes (#470).

## References

- parent — none
- related — https://github.com/mgd43b/plotroom/issues/470, the webhook case of the same audit
- evidence — https://github.com/mgd43b/plotroom/issues/470#issuecomment-7636456846, Notes: the two-a-poll limit seen live on the published 0.8.1
- related — https://github.com/mgd43b/plotroom/issues/454, what the audit judges

## Notes

- Decision: 2026-12-11, filed and built on mgd43b's go-ahead: "Yes, file and fix both".
- Code locations, for the builder: `TERMINAL_PULL_DETAIL_BUDGET` in `src/plotroom/core/github.py`; `TERMINAL_DETAIL_TARGETS` in `src/plotroom/adapters/store_sqlite/github_sql.py`; `REVIEW_DEADLINE` and `pending_numbers` in `src/plotroom/core/outside_merge.py`. `tests/fakes.py` selects the targets itself, so keep it in step.
- Suggested direction (coordinator), for the builder to judge: order the waiting merges first within the same budget.
- Limit: the budget still holds. At `poll_seconds = 600`, two reads a poll give about 12 reads before the deadline, so a burst of more than about 12 outside merges can still leave some `unreadable`. A webhook avoids the wait.
- Risk: medium, because an order that is wrong the other way stops old pull requests from ever being read.
- Severity: P2. The merge still reaches a person as `unreadable`, and a webhook avoids the queue.
