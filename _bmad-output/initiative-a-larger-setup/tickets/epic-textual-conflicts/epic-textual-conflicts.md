---
tracker_id: "506"
remote: "https://github.com/mgd43b/plotroom/issues/506"
tracker_status: in-progress
status: in-progress
type: epic
title: "Textual conflicts before landing"
parent: initiative-a-larger-setup
covers: [R3]
sources:
  - _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md
companions:
  - _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md
after: [epic-github-at-scale]
refined: true
risk: high
---

# Textual conflicts before landing

## Description

Path overlaps cannot predict a textual merge. Compare pinned PRs, the tip and queued candidates, then notify the waiting lane on landing.

## Outcome

A queue builder and the affected lanes see likely textual conflicts before choosing a candidate.

## Requirements

- R1 (parent R3) — Predict text conflicts against the default branch, other PRs and queue candidates. Warn at assignment, in next and at the gate, then prompt each waiting PR once per landing.

## Constraints

C4, C7, C8, C10 and AD-11, AD-13, AD-16, AD-18 apply in particular. Each feature defaults to off and leaves a small github.com setup unchanged. Ledger migration for 91 — yes.

## Acceptance

**Given** a waiting PR with a confirmed collision
**When** the other PR lands and the poll is replayed
**Then** only one prompt names the updated default branch.

## Done when

- Clean, conflicting and queue-only cases produce the expected gate context and assignment warnings.
- A replayed merge yields one prompt per waiting PR to merge the updated default branch.
- **Verified when** all listed checks pass, the release record includes the live small github.com comparison with the feature off, and the retrospective records the verdict and follow-ups.

## Boundaries

Owns the read-only comparison and candidate input. Epic 103 supplies live train state. Existing path checks and verdict rules stay intact.

## References

- parent — _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md, R3
- architecture — _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md, Invariants & Rules

## Notes

- Risk: high. A bad recommendation could direct a lane to the wrong base.
- Extra check: Inject an out-of-order candidate comparison while the default tip moves and check that the old warning cannot replace the new result.

- Decision: 2026-12-19, the first integrated check is story 91. Use temporary Git histories and a candidate double to inspect warnings, cache misses and the single landing item.
