---
id: 108
type: bug
title: "Preserve outstanding worker dispatches when tracking is disabled"
parent: epic-remote-jobs
covers: [R1]
after: []
refined: true
hitl: false
risk: high
tracker_id: "537"
remote: "https://github.com/mgd43b/plotroom/issues/537"
tracker_status: review
status: built
---

# Preserve outstanding worker dispatches when tracking is disabled

## Description

Removing the last job target can let a lane archive while a worker still owes a report. Story 96 covers normal disconnects. The original dispatch must remain recoverable through opt-out and restore.

## Reproduction

1. At `22c3348`, use a detached worker double and temporary SQLite ledger. Dispatch a start and withhold the outcome.
2. Reopen the project with no targets. Archive the lane. The archive succeeds.
3. Restore the original target and submit the completion report. It fails with `remote job requires a current lane` and the result remains uncollected.
4. Repeat for a dispatched cancellation. For each action use separate eligible lanes, one with no open steps for `lane_archive` and one with a confirmed merge, no open PR and an open step for `lane_archive_settle`.

## Cause Hypothesis

The archive check appears to depend on having job settings in memory. Removing the final target leaves a durable dispatch without an active guard.

## Acceptance Criteria

1. **Protect both archive paths** (R1)
   **Given** a dispatched start or cancellation for which the worker has yet to report the outcome
   **When** the last target is removed, the ledger reopens and the orchestrator tries `lane_archive` or `lane_archive_settle`
   **Then** each path refuses with a reconciliation reason, leaves the lane current and preserves the dispatch and unsettled steps. No disabled work is dispatched or polled.
2. **Reconcile the original action** (R1)
   **Given** the original target is restored
   **When** the bound worker reports the matching outcome twice across another restart
   **Then** one outcome is recorded against the original project, lane, worker, job and action key. Collect a completed result once. Neither start nor cancel repeats. Both archive paths can proceed once all obligations are met.
3. **Preserve opt-out** (R1)
   **Given** a project that has never enabled jobs
   **When** it reopens and archives an otherwise eligible lane by either path
   **Then** archive succeeds without host polling, job dispatch or a new reconciliation requirement.
4. **Check the reproduction**
   **Given** the original fixture and the related cases above
   **When** the regression suite runs
   **Then** it detects the original defect and passes with the required behavior. If the current build already meets all criteria, record the revision and passing evidence in Notes in place of a change.

**Verified when** CI covers both action types against both archive paths and the never-enabled control, with worker traces and ledger receipts showing exactly one reconciliation.

## Boundaries

Execution stays with the worker. A refused cancellation stays refused. Fresh liveness and identity checks still apply.

## References

- parent — _bmad-output/initiative-a-larger-setup/tickets/epic-remote-jobs/epic-remote-jobs.md, Requirements R1
- retrospective — _bmad-output/initiative-a-larger-setup/tickets/epic-remote-jobs/epic-remote-jobs-retrospective.md, Findings and Behavior verification
- write-list — _bmad-output/initiative-a-larger-setup/tickets/write-list-2026-12-19-retrospective-candidates.md, J1

## Notes

- Risk: high. Premature archive can strand a result or prompt a duplicate launch.
- Extra check: Restore a different target under the same alias and verify that a mismatched report cannot clear the obligation.
