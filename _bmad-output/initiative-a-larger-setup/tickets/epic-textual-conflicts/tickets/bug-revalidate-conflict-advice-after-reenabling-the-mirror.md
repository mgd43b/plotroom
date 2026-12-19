---
id: 107
type: bug
title: "Revalidate conflict advice after reenabling the mirror"
parent: epic-textual-conflicts
covers: [R1]
after: []
refined: true
hitl: false
risk: high
tracker_id: "536"
remote: "https://github.com/mgd43b/plotroom/issues/536"
tracker_status: review
status: built
---

# Revalidate conflict advice after reenabling the mirror

## Description

A lane can see conflict advice for an old head after the mirror comes back. Story 91 covers live pin changes. This extends that guarantee across a restart with comparisons disabled.

## Reproduction

1. Use a temporary train board and mirror for one repository at `22c3348`. Keep trains enabled and the candidate set empty. Cache conflicts for PR 1 against the default tip and PR 2.
2. Reopen the ledger without the mirror. Poll PR 1 at `sha(77)` in place of `sha(1)`. The new head merges cleanly with both.
3. Restore the mirror and refresh. The ledger shows the new head, yet the mirror receives zero calls and both stale conflicts remain in gate detail.

## Cause Hypothesis

An unchanged train candidate set can skip reconciliation on startup. A cached pair may then suppress a comparison even though the head or tip moved.

## Acceptance Criteria

1. **Reject stale advice** (R1)
   **Given** unchanged train candidates and a head or default tip that moved while the mirror was off
   **When** the mirror returns and the orchestrator calls `lane_start`, `next` or `merge_gate` before refresh completes
   **Then** none of those surfaces presents the old result as current. A missing comparison cannot count as clean.
2. **Check both directions** (R1)
   **Given** one clean pair that now conflicts and one conflict that is now clean
   **When** the mirror checks the new pins after a head or tip change with no candidates, or after a head outside an unchanged nonempty candidate set moves
   **Then** assignment, `next` and gate detail agree on the new collisions alone. Unchanged comparisons remain reusable.
3. **Preserve landing receipts** (R1)
   **Given** a waiting PR already prompted for a landing
   **When** comparisons resume and the landing is replayed after another restart
   **Then** the original receipt survives and the waiting PR still has exactly one `remerge_now` for that landing.
4. **Check the reproduction**
   **Given** the original fixture and the related cases above
   **When** the regression suite runs
   **Then** it detects the original defect and passes with the required behavior. If the current build already meets all criteria, record the revision and passing evidence in Notes in place of a change.

**Verified when** CI records fresh comparisons for each changed input, the correct advice at all three surfaces in both directions and a single prompt through replay.

## Boundaries

Keep comparisons read-only. Preserve path checks, gate verdict rules and the default with the mirror off.

## References

- parent — _bmad-output/initiative-a-larger-setup/tickets/epic-textual-conflicts/epic-textual-conflicts.md, Requirements R1
- retrospective — _bmad-output/initiative-a-larger-setup/tickets/epic-textual-conflicts/epic-textual-conflicts-retrospective.md, Findings and Behavior verification
- write-list — _bmad-output/initiative-a-larger-setup/tickets/write-list-2026-12-19-retrospective-candidates.md, C1

## Notes

- Risk: high. Stale advice can steer a lane toward the wrong base.
- Extra check: Complete an older comparison after the fresh one and verify it cannot replace the current advice.
