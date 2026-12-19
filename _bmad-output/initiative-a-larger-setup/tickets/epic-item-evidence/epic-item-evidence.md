---
tracker_id: "509"
remote: "https://github.com/mgd43b/plotroom/issues/509"
tracker_status: done
status: done
type: epic
title: "Evidence for each work item"
parent: initiative-a-larger-setup
covers: [R7]
sources:
  - _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md
companions:
  - _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md
after: [epic-github-at-scale]
refined: true
risk: high
---

# Evidence for each work item

## Description

Checklist steps belong to a PR head. Add independent requirements, owner receipts, gaps and release-based routing per work item.

## Outcome

Owners learn which evidence a release unlocks and lanes see failed checks return as gaps.

## Requirements

- R1 (parent R7) — Track owner, environment and minimum release for each required receipt. Route requests on release, return gaps and report a pass only for complete evidence.

## Constraints

C1, C3, C4, C7, C11 and AD-2, AD-17, AD-18 apply in particular. Each feature defaults to off and leaves a small github.com setup unchanged. Ledger migration for 95 — yes.

## Acceptance

**Given** a release unlocking two outstanding requirements
**When** one owner returns a failed receipt
**Then** the item shows a gap and the lane receives the reason.

## Done when

- A release fixture requests only newly eligible evidence from the right owners.
- An item passes only with all current receipts. A failed receipt reopens a gap.
- **Verified when** all listed checks pass, the release record includes the live small github.com comparison with the feature off, and the retrospective records the verdict and follow-ups.

## Boundaries

Owns evidence state and routing. Reads ticket definitions and release facts without deploying, editing tickets or replacing checklists.

## References

- parent — _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md, R7
- architecture — _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md, Invariants & Rules

## Notes

- Risk: high. Missing evidence could be mistaken for approval.
- Extra check: Replay a release after changing its owner mapping and inspect both owners' queues for obsolete requests.

- Decision: 2026-12-19, the first integrated check is story 95. Replay a mixed release matrix and compare requests and item states with expected owners.
