---
id: 94
type: story
title: "Gate stacked trains on the tested tip"
parent: epic-stacked-trains
covers: [R1]
after: ["100.89", "100.90", "101.91"]
refined: true
hitl: false
risk: high
tracker_id: "517"
remote: "https://github.com/mgd43b/plotroom/issues/517"
tracker_status: backlog
status: in-progress
---

# Gate stacked trains on the tested tip

## Description

The single-PR gate produces a head-pinned command. Live execution belongs to the clerk or orchestrator. Even with controller_merges enabled, the daemon currently dispatches only to injected fixtures. A head pin alone cannot guarantee the tested tip.

Track ordered candidates, advise the clerk or orchestrator, reject stale passes and unwind failures.

## Requirements

1. **Build bounded trains** (R1)
   **Given** an authorized queue submission and configured positive maximum size and stack depth
   **When** a train stacks on the default tip or a preceding candidate
   **Then** retain member PRs and heads in order, predecessor, exact tested base, resulting candidate SHA and result across restart. Accept the limits and refuse exceeding either without partial state. Feed active candidates and invalidations to 91. With comparison enabled, verify a queue-only warning and its removal using actual train state.
2. **Simulate landing a passing train** (R1)
   **Given** a trusted pass bound to that exact train, all member rules satisfied and tested base still the default tip
   **When** the gate evaluates and a clerk or orchestrator exercises the landing fixture
   **Then** return the same pinned verdict on both paths and land the tested result once. Record the observed merge. With 91 enabled, replay the landing and verify exactly one prompt to each affected waiting PR's lane. A dependent pass becomes eligible only when its own tested base is the actual tip.
3. **Reject stale or unsafe passes** (R1)
   **Given** a different tip, changed member, reordered train, discarded parent, pending result, freeze or failed fixed rule
   **When** evaluation or dispatch runs, including a tip race after evaluation
   **Then** refuse or invalidate without writing. The fixture must compare tip and exact candidate atomically at simulated landing. Preserve the marked-fix rule on red main and the deploy freeze.
4. **Unwind a failure** (R1)
   **Given** a failed train with a known failing member, several descendants and an independent train
   **When** the authenticated result arrives and is replayed after restart
   **Then** discard all descendants, return their members and unaffected eligible members of the failed train to the queue once, send one keyed hold to the failing member's lane and preserve the independent train. Ignore late passes for discarded candidates. Escalate unknown attribution or unroutable holds without guessing.
5. **Keep authority separate** (R1)
   **Given** train tracking on with either value of controller_merges
   **When** a train passes
   **Then** on a live project the daemon returns a pinned verdict to the clerk or orchestrator and never attempts a train write. No trigger, report text or tracking option can grant merge rights. Suppress independent head-only merge commands for train members, including pending and stale trains. With tracking off retain today's single-PR behavior.

Verify: Run the queue double through a successful landing, tip race, failed ancestor and limit violations.

**Verified when** the fixture tests pass in CI and, after release, the verification lane records the version and a before-and-after check on a live small github.com setup with the feature off. Compare single-PR gate advice and confirm no queued writes or train state appear.

## Boundaries

- This feature defaults to off. A small github.com setup works unchanged without new settings. Do not select winners, start CI reruns or relax checks. Use the existing keyed send path. Story 93 is optional. Both pins travel with the verdict. Only an injected fixture may simulate landing. There is no live atomic writer.
- Ledger migration — yes. Persist trains, order, result identities, queue transitions and hold keys on the project ledger. Existing PRs start outside trains.
- Ship one feature PR with tests, a short section in docs/ and the README status update. Include a migration note and test backup and upgrade of an existing ledger.

## References

- parent — _bmad-output/initiative-a-larger-setup/tickets/epic-stacked-trains/epic-stacked-trains.md, Requirements R1
- guide — docs/features.md, Local merge readiness
- rules — _bmad-output/initiative-orchestration-control-plane/tickets/epic-merge-controller/epic-merge-controller.md, R1–R5

## Notes

- Decision: 2026-12-19, approved lane order. Prepare separate queue fixtures only until 93 lands. Take the shared files and runtime from that head. Pickup is not a runtime dependency.

- Decision: On 2026-12-19, the coordinator asked “Approve the list with all six recommended options?” Matt answered “Yes, all recommended”. Return train verdicts for clerk or orchestrator execution. Exercise landing only in a fixture. No live atomic writer (C1, C3, C4, R10, R22, AD-8, AD-11, AD-16).
- Risk: high. An invalid pass could land untested changes.
- Extra check: Substitute a different member order under a reused result ID and verify neither the original verdict nor its audit trail changes.
