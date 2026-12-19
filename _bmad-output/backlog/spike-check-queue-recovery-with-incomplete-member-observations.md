---
id: 112
type: spike
title: "Check queue recovery with incomplete member observations"
parent: none
covers: []
after: []
refined: true
hitl: false
risk: medium
tracker_id: "541"
remote: "https://github.com/mgd43b/plotroom/issues/541"
tracker_status: backlog
---

# Check queue recovery with incomplete member observations

## Description

Can an admitted member become incomplete through a supported read or recovery path? The queue maintainer needs that answer to decide whether unwind must retain a pending member. No other ticket waits on this spike.

## Reproduction

1. At `22c3348`, use the train stack fixture. Fail the ancestor with PR 2 at fault. With complete observations, PRs 1, 3 and 4 wait and PR 2 gets one hold.
2. Repeat after injecting `complete=False` for nonculprit PR 3 before unwind. Restore its open row afterward. Only PRs 1 and 4 wait.
3. The injection bypassed the normal pull reader. It demonstrates the consequence of an incomplete row without establishing reachability.

## Approach

Trace a previously admitted member through normal polling, ledger migration and partial recovery. Compare each path with the injected case and a genuinely closed PR. Record the transition evidence and the resulting queue rule in this ticket's Notes.

## Acceptance Criteria

1. **Establish reachability**
   **Given** a complete member already admitted to a train
   **When** each supported path encounters missing or partial observations
   **Then** record which paths can persist an incomplete member at unwind, with a reproducible example or the invariant that prevents it.
2. **If reachable, protect the member**
   **Given** a supported path leaves PR 3 unresolved at unwind
   **When** the open observation returns and repeats through restart
   **Then** keep it visible for review or requeue it once when eligible. Do not silently lose it, admit it while incomplete or requeue a confirmed closed PR.
3. **If unreachable, protect the invariant**
   **Given** supported paths preserve completeness
   **When** the reader encounters partial input for an admitted member
   **Then** a boundary test proves the invariant and Notes explain why the injected state bypasses it. Preserve normal unwind order.

**Verified when** the queue maintainer can reproduce the recorded conclusion from CI, including the complete control, PR 2's single hold, the independent train and the applicable recovery or reader test.

## Boundaries

Keep landing fixture-only. Change queue behavior only if a supported path reaches the incomplete state.

## References

- parent — none
- retrospective — _bmad-output/initiative-a-larger-setup/tickets/epic-stacked-trains/epic-stacked-trains-retrospective.md, Findings and Behavior verification
- write-list — _bmad-output/initiative-a-larger-setup/tickets/write-list-2026-12-19-retrospective-candidates.md, T2

## Notes

- Risk: medium. Treating missing evidence as closure can silently drop a waiting PR.
