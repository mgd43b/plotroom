---
tracker_id: "508"
remote: "https://github.com/mgd43b/plotroom/issues/508"
tracker_status: done
status: done
type: epic
title: "Stacked trains at the merge gate"
parent: initiative-a-larger-setup
covers: [R6]
sources:
  - _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md
companions:
  - _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md
after: [epic-github-at-scale, epic-textual-conflicts]
refined: true
risk: high
---

# Stacked trains at the merge gate

## Description

Single-PR verdicts and fixture writes have no train lineage. Track ordered candidates, advise the clerk or orchestrator, reject stale passes and unwind failures.

## Outcome

The clerk can tell which tested train is still safe to land and which candidates need another run.

## Requirements

- R1 (parent R6) — Record bounded trains and their exact tested bases, return fresh passing verdicts to the clerk or orchestrator, test landing only in a fixture, and unwind failures with holds.

## Constraints

C1, C3, C4, C10 and AD-8, AD-11, AD-14, AD-16 apply in particular. Each feature defaults to off and leaves a small github.com setup unchanged. Ledger migration for 94 — yes.

## Acceptance

**Given** two stacked trains
**When** the parent fails after its child passes
**Then** the child cannot land and its members return to the queue once.

## Done when

- Only an exact passing train can land in the queue double. A changed tip blocks it.
- A failure invalidates descendants and sends one hold. The conflict map follows candidate changes.
- **Verified when** all listed checks pass, the release record includes the live small github.com comparison with the feature off, and the retrospective records the verdict and follow-ups.

## Boundaries

Owns train lineage, limits, results and the candidate feed to epic 101. A queue never grants merge authority or schedules CI reruns.

## References

- parent — _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md, R6
- architecture — _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md, Invariants & Rules

## Notes

- Risk: high. An invalid pass could land untested changes.
- Extra check: Submit a forged pass from a worker and check that neither the candidate feed nor the verdict changes.

- Decision: 2026-12-19, the first integrated check is story 94. Run the queue double through a successful landing, tip race, failed ancestor and limit violations.
- Decision: 2026-12-19, story 94. Return train verdicts for clerk or orchestrator execution. Exercise landing only in a fixture. No live atomic writer (C1, C3, C4, R10, R22, AD-8, AD-11, AD-16).
