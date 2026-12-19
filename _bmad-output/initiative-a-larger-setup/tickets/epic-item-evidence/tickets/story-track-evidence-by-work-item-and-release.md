---
id: 95
type: story
title: "Track evidence by work item and release"
parent: epic-item-evidence
covers: [R1]
after: ["100.89", "100.90"]
refined: true
hitl: false
risk: high
tracker_id: "518"
remote: "https://github.com/mgd43b/plotroom/issues/518"
tracker_status: review
status: built
---

# Track evidence by work item and release

## Description

lane_ready checklists follow a particular PR and head. run_report records run state and deployment observations carry environment, SHA and state. They lack an ordered release identity and a work item's required proof. Existing routes already identify owning lanes. The current ready-work mirror alone cannot track requirements after assignment.

Add independent requirements, owner receipts, gaps and release-based routing per work item.

## Requirements

1. **Declare requirements** (R1)
   **Given** a read-only work-item source with test receipts, deployed checks, measurements or local runs
   **When** a versioned, structured requirement set is read, including two checks of one kind in different environments
   **Then** show each required kind, its owner, environment and minimum release, with an explicit local or unrestricted case. Start tracked items in needs evidence. Keep the requirements available when the item leaves the ready list. Leave untracked items alone.
2. **Pass only with complete proof** (R1)
   **Given** several required kinds with distinct owners
   **When** authorized structured receipts arrive for the current requirements
   **Then** show passed only after every current requirement passes independently, including both environments. Keep provenance and reject another project, owner, environment, outdated release or superseded requirement. An unknown release order cannot qualify by SHA or string comparison.
3. **Return a gap** (R1)
   **Given** a required check fails, including after a previous pass
   **When** the current receipt commits
   **Then** show gap and send the reason and evidence reference back to the assigned lane once. A corrected receipt can clear the gap. A replay or older receipt cannot erase a newer failure.
4. **Route only newly eligible work** (R1)
   **Given** a mixture of blocked, already eligible and satisfied requirements across two environments and versions
   **When** an authorized environment source reports a successful release with a comparable version under the configured release ordering
   **Then** request exactly the newly eligible outstanding requirements by item, requirement version, kind and environment from their respective owners. Ignore failed, older, duplicate and unrelated releases. Missing owners raise a routing item. Restart does not resend.
5. **Preserve decision boundaries** (R1)
   **Given** an item passes
   **When** the orchestrator reads its ticket and lane
   **Then** neither the source ticket nor a checklist, archive, deployment or approval has changed automatically.

Verify: Replay a mixed release matrix and compare requests and item states with expected owners.

**Verified when** the fixture tests pass in CI and, after release, the verification lane records the version and a before-and-after check on a live small github.com setup with the feature off. Compare an ordinary checklist, a run report and existing route behavior without evidence requests.

## Boundaries

- This feature defaults to off. A small github.com setup works unchanged without new settings. C1, C3, C4, C7, C11 and AD-17 keep deployment status and ticket definitions read-only. Use existing worker delivery or board items. No job runner is required.
- Ledger migration — yes. Store versioned requirements, release observations, receipts and request identities. Carry forward existing checklists without synthesizing passes.
- Ship one feature PR with tests, a short section in docs/ and the README status update. Include a migration note and test backup and upgrade of an existing ledger.

## References

- parent — _bmad-output/initiative-a-larger-setup/tickets/epic-item-evidence/epic-item-evidence.md, Requirements R1
- guide — docs/features.md, Post-merge checklists
- tools — docs/tools.md, Keep promises

## Notes

- Decision: 2026-12-19, approved lane order. Hand off the shared integration and run report files to 96 after landing.

- Risk: high. Missing evidence could be mistaken for approval.
- Extra check: Change a requirement after a pass and check that the obsolete receipt cannot satisfy it.
