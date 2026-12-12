---
id: 86
type: bug
title: "A webhook-woken read of main never opens or clears main_red"
parent: none
covers: []
after: []
assignee: ""
refined: true
hitl: false
risk: medium
severity: P2
tracker_id: "494"
remote: "https://github.com/mgd43b/plotroom/issues/494"
tracker_status: backlog
---

# A webhook-woken read of main never opens or clears main_red

## Description

A completed CI run on the default branch wakes the poller, which reads main and its CI at once. It then stops without judging what it read, so the `main_red` item neither opens when main breaks nor clears when main recovers. Both wait for the scheduled poll, which can be many minutes away. A burst of other deliveries can also spend the minute's woken requests, so main is not read at all until the scheduled poll. The item should follow main's CI within about a minute of the delivery.

## Reproduction

1. Run the daemon with a webhook signing secret, `ci_workflow` set and `poll_seconds = 300`.
2. Let a CI run on the default branch fail, and let GitHub deliver its completed `workflow_run`.
3. Read the orchestrator's items before the next scheduled cycle ends.
4. Let the next CI run on the default branch pass, and repeat step 3.

Actual: after step 2 the stored CI history has the failed run and there is no `main_red` item. After step 4 the item is still open. In a trial on a private consumer repository, each webhook came within 8 seconds, and the item appeared 1 min 45 s, 6 min 44 s and 5 min 42 s after the failed run ended. One item also stayed open after main recovered.

Expected: the woken read opens the item, and the next one clears it.

The same trial had 140 woken polls in about 6 hours stop with "the forced-request cap is reached".

## Cause Hypothesis

Only a whole pass over the repository ends with the report step. The woken read of main refreshes the same evidence and returns without it.

For the burst: a project's woken polls share one allowance of requests a minute, first come, first served. A batch starts as soon as one request is free. When the allowance then runs out, the batch ends and what it was asked to read is forgotten, main included.

## Acceptance Criteria

1. **A failed run on main opens the item without a scheduled cycle**
   **Given** a project with `ci_workflow` set and main green
   **When** a completed, failed `workflow_run` on the default branch is delivered and its woken poll runs
   **Then** one `main_red` item is open for that run before any scheduled cycle
   **And** the woken poll reads no job log; the next scheduled poll adds the logs to the same item.
2. **A passing run clears it the same way**
   **Given** that open item
   **When** a completed, successful `workflow_run` on the default branch is delivered and its woken poll runs
   **Then** the item is closed before any scheduled cycle.
3. **A burst of other deliveries does not hide main's result**
   **Given** woken polls for `check_run` deliveries have used all that other woken work may spend in the minute
   **When** main's completed run is delivered
   **Then** main's CI is read and the item opens, after at most a minute's wait for the allowance
   **And** this holds when the list of waiting reads is full.
4. **Woken work stays bounded**
   **Given** any mix of deliveries
   **When** woken polls run
   **Then** their starts and requests in any minute stay under a fixed, documented limit
   **And** main's read stops at the rate floor, at a cooldown and when the scheduled poll is due, as other woken reads do.
5. **One wake reports once**
   **Given** a delivery for main and one that asks for the whole repository in the same batch
   **When** the batch runs
   **Then** the report step runs once.
6. **A woken poll cut off partway leaves a consistent state**
   **Given** a woken poll that has read main's CI
   **When** it is stopped before its remaining reads
   **Then** the item still follows the CI that was read
   **And** a poll stopped before it has read main's CI changes neither the stored CI nor the item
   **And** the next scheduled poll brings the item to the same state as if nothing had been cut off.
7. **Docs**
   **Given** `docs/`
   **When** an operator reads about webhooks or about `main_red`
   **Then** it says that a woken read of main opens and clears the item, and what woken work may spend.
8. **Tests cover the condition found and fixed**
   **Given** the test suite
   **When** it runs
   **Then** tests that fail on the defect and pass on the fix cover criteria 1 to 3, and tests cover criteria 4 to 6.
9. **Or: no change is needed, with proof**
   **Given** the reproduction
   **When** it is run on the current code
   **Then** the expected behavior already holds, with the evidence recorded in Notes; this supersedes 1 to 8.

## Boundaries

- Must not change: the rules that decide whether main is red, what the item holds, and that an acknowledged item is not reopened by later evidence for the same run.
- Must not change: the ledger's schema.
- Out: the order of reads in a scheduled cycle, and its job-log reads.

## References

- parent — none
- docs — docs/features.md, section "Wake polling from GitHub webhooks"
- docs — docs/tools.md, the `main_red` item
- related — https://github.com/mgd43b/plotroom/issues/439, woken polls
- related — https://github.com/mgd43b/plotroom/issues/470, the same gap for the outside-merge audit

## Notes

- Decision: 2026-12-12, filed and built on mgd43b's go-ahead: "File and fix". It covers this ticket, its issue and one PR, not a release.
- Code locations, for the builder: `_report_red_main`, `_forced_main` and `_forced_batch` in `src/plotroom/adapters/github/details.py`; `WakeQueue` in `src/plotroom/adapters/github/wake.py`.
- Risk: medium, because the limits on woken requests protect a rate limit other tools share, and a wrong report hides or invents a broken main.
- Severity: P2. The scheduled poll does open and clear the item, late.
- Finding, not a criterion: in the trial one scheduled cycle that ended 66 seconds after a failed run on main did not raise the item, and the next one did. The code can miss it in the ways below, and each ends at the next cycle that reads main. Which one happened is not established: it needs that cycle's duration and its log lines.
  1. A scheduled cycle reads main's CI near its start and reports from that read at its end, so a run that completes in between is missed. It explains the trial's case only if that cycle read main's CI more than about 66 seconds before it ended. A test shows this way.
  2. When the failed run's job list cannot be read, the CI read is kept with its jobs marked unread. The verdict is then unreadable, the item is left as it was, and no log line says so.
  3. A cycle whose pull request list poll fails or does not commit skips the detail pass, the report included. Its log line about requests is still written.
  4. A rate limit anywhere in the detail pass ends it before the report. A hold under the rate floor skips the report too. Both are logged.
  No conditional request is involved: the reads of main's runs send no `ETag`. GitHub listing the run late would look the same and cannot be ruled out from the code. None of these is in the woken path. The woken read covers the first, because a delivery that arrives during a cycle wakes a read right after it.
