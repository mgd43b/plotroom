---
title: "Keep dispatched work recoverable through opt-out"
type: bugfix
ticket: 108
created: '2026-12-19'
status: built
baseline_revision: '17c073f8c0c9045096f325c13e447a956b4f2b1b'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

Removing the last worker target lets an orchestrator retire a lane before its worker can report a result. Restoring the target then leaves the worker locked out. Make archive eligibility depend on durable, project-scoped dispatch records, including during opt-out.

## Boundaries & Constraints

Workers alone execute and check actions. Keep process identity, target matching, authorization, cancellation refusal, liveness and one-shot keys unchanged. Keep jobs off by default. No migration, host access, new polling or global scan on startup.

## I/O & Edge-Case Matrix

| Scenario | Input | Expected behavior | Error handling |
|---|---|---|---|
| Last target removed | Start awaiting receipt | Lane stays current | Reconciliation conflict |
| Last target removed | Dispatched cancellation, even with a completed job | Steps stay open | Same refusal |
| Alias reused | Another target root | Original dispatch survives | Reject report |
| Original target restored | Same worker and outcome twice | One action and one outcome | Retry is safe |
| No dispatch history | Eligible archive | Normal retirement | No extra requirement |

</frozen-after-approval>

## Code Map

- `src/plotroom/core/ledger.py` supplies job settings to both writer paths. Preserve the store project even for an empty target set.
- `src/plotroom/core/unit_of_work.py` constructs the optional service. Both archive paths reach `save_lane` inside the transaction. Keep the service absent with no targets.
- `src/plotroom/adapters/store_sqlite/remote_jobs_sql.py` already checks dispatched work by project and lane. Reuse `outstanding` through the optional writer port.
- `tests/test_remote_jobs.py` provides DetachedHost and fixed identities. Reuse the real writer with `test_checklist_lifecycle.prepare` and `test_trigger_actions.pull` to qualify settlement.

## Tasks & Acceptance

- [x] Add `tests/test_remote_job_archive.py` with separate temporary ledgers for each action and archive path, including disabled controls. Show the original failure before changing the guard.
- [x] Change the project plumbing and the guard in `core/ledger.py` and `core/unit_of_work.py`. Keep the archive check in the same transaction as settlement.
- [x] Document recovery after configuration removal in `docs/tools.md`.

Given a start or cancel handed to a worker, when the ledger reopens with tracking off, then either eligible archive refuses, leaves the lane and steps intact and issues no work. Given a changed root, when the worker responds, then the original obligation remains. Given the restored target, when the matching worker reports twice across restart, then the original binding and keys survive, any result is collected once and archive succeeds. Given a never-enabled ledger, when either archive runs, then it succeeds with no job polling.

## Implementation Notes

The writer retains the project for archive checks even without job targets. All four action and archive combinations reproduced premature archive before the guard changed. Both never-enabled controls passed. All 67 worker and settlement cases then passed, including the canceled job with a racing result. Ruff and Pyright passed.

## Plan Change Log

## Review Triage Log

Quick review found no issues. No findings were deferred.

## Verification

- `uv run --frozen python -m pytest -q tests/test_remote_job*.py tests/test_archive_settle.py` should pass all worker and settlement cases.
- Check changed Python files with Ruff and Pyright. Inspect worker traces and the persisted action and result records across reopens.

## Code Review

### 2026-12-19

- [x] Added an unrelated lane to the opt-out fixture. Its successful archive proves the outstanding worker dispatch blocks only the original lane.
