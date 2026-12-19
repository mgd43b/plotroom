---
id: 111
type: story
title: "Check the destination of a delayed train hold"
parent: none
covers: []
after: []
refined: true
hitl: false
risk: high
tracker_id: "540"
remote: "https://github.com/mgd43b/plotroom/issues/540"
tracker_status: review
status: built
---

# Check the destination of a delayed train hold

## Description

A train hold names a lane in its text but can wait for delivery while the worker's destination changes. Check the intended session again when delivering the hold.

## Reproduction

1. At `22c3348`, use the train stack fixture with two lanes sharing one routed worker. Fail a candidate with PR 2 as the culprit.
2. Inspect the queued action. The probe found one worker send naming the lane in text and no review item.
3. Delay delivery. In separate runs archive the intended lane, change its route or leave the shared route ambiguous. Inspect the actual recipient and the orchestrator's items after restart.

## Requirements

1. **Deliver to the intended session**
   **Given** a failed candidate and a delayed hold for one of two lanes sharing a worker
   **When** delivery resumes with a unique, current route for the intended lane and session
   **Then** only that session receives the hold naming its PR and candidate. A worker name alone cannot select the other session.
2. **Escalate an unsafe route**
   **Given** the lane is archived, its route changes or the destination is ambiguous
   **When** the hold is ready for dispatch
   **Then** send nothing to a stale or unverified session. If the intended session cannot be confirmed, the orchestrator gets one actionable routing item naming the lane, PR and candidate.
3. **Deduplicate across restart**
   **Given** a hold was sent or referred for review
   **When** the failed observation and delivery are replayed across restart
   **Then** there is one logical hold per failed candidate and PR. Replay produces no duplicate delivery or review item. A later distinct failed candidate remains eligible.

**Verified when** CI compares the recipient trace and review items for shared, changed, archived and valid destinations before and after replay.

## Boundaries

Preserve queue unwind, independent trains and gate decisions. Use a transport double and a simulated queue.

## References

- parent — none
- retrospective — _bmad-output/initiative-a-larger-setup/tickets/epic-stacked-trains/epic-stacked-trains-retrospective.md, Findings and Behavior verification
- write-list — _bmad-output/initiative-a-larger-setup/tickets/write-list-2026-12-19-retrospective-candidates.md, T1

## Notes

- Risk: high. A misdirected hold can stop the wrong lane while the intended lane continues.
- Extra check: Reuse the archived lane's former route for another session before a retry and verify it receives nothing.
