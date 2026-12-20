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
tracker_status: review
status: built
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

### Finding on 2026-12-19

No supported read, upgrade or recovery path studied can persist an incomplete pull for
a member already admitted to a train. Keep the current unwind rule. Reproduce with
`uv run --frozen python -m pytest -q tests/test_train_recovery.py`.

Admission in `TrainQueue.submit` requires a complete open pull at the pinned head.
List and on-demand reads both parse the required head fields before calling
`core/github.py::_project_pull`, which writes a complete row. Merge enrichment updates
only a complete merged pull and preserves its completeness. Walk recovery clears progress
markers without deleting pulls. Incomplete file and CI data use separate resource rows.

| Case for admitted PR 3 | Evidence before unwind | Waiting PRs after failure and replay |
|---|---|---|
| Normal list read | New timestamp, complete and open | 1, 3, 4 |
| Omitted from list | Original row unchanged | 1, 3, 4 |
| Malformed head on page two | Poll fails after page one commits PR 9. PR 3 survives restart unchanged | 1, 3, 4 |
| Files endpoint returns 503 | File resource incomplete, original pull unchanged | 1, 3, 4 |
| Upgrade from 0035 | Populated stack and original pull survive migration | 1, 3, 4 |
| Confirmed closure | Complete and closed, child invalidated before parent failure | 1, 4 |
| Direct writer injection | Incomplete and open | 1, 4 even after restoring the complete open row |

Revision 0010 defaults existing pulls to complete. Revision 0035 creates empty train
tables, so earlier ledgers have no admitted members. Revisions 0036 through 0039 do
not rewrite pull completeness. The injection bypasses the reader with a direct
`save_pull_request` call. Unwind records that member as closed and restoring the row
cannot change the recorded disposition. Each case preserves the independent train and
delivers one keyed hold for PR 2 across a second restart and repeated result.
