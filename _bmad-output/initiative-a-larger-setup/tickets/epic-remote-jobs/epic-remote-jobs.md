---
tracker_id: "510"
remote: "https://github.com/mgd43b/plotroom/issues/510"
tracker_status: in-progress
status: in-progress
type: epic
title: "Durable remote jobs"
parent: initiative-a-larger-setup
covers: [R8]
sources:
  - _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md
companions:
  - _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md
after: [epic-github-at-scale]
refined: true
risk: high
---

# Durable remote jobs

## Description

Run reports describe state and budget stops send messages. Track jobs launched by the worker, poll for and collect results, and guard cancellation.

## Outcome

An orchestrator can recover a job after losing its connection without risking a duplicate launch or blind cancellation.

## Requirements

- R1 (parent R8) — Record worker-run jobs, poll for their results and collect them after disconnect. Only the worker executes jobs. Refuse cancellation without fresh liveness.

## Constraints

C1–C4, C7, C11 and AD-8, AD-12, AD-14, AD-15, AD-17 apply in particular. Each feature defaults to off and leaves a small github.com setup unchanged. Ledger migration for 96 — yes.

## Acceptance

**Given** a job running across disconnect
**When** the host becomes reachable with a complete result
**Then** the result is collected once without a duplicate start or blind cancel.

## Done when

- A detached job finishes during disconnect and the result survives replay exactly once.
- A cancellation refused during an outage never runs on recovery without a new authorized request.
- **Verified when** all listed checks pass, the release record includes the live small github.com comparison with the feature off, and the retrospective records the verdict and follow-ups.

## Boundaries

Owns job records and reconciliation. The worker owns execution. Plotroom only tracks jobs, polls for results and guards cancellation. Job results never establish approval or evidence automatically.

## References

- parent — _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md, R8
- architecture — _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md, Invariants & Rules

## Notes

- Risk: high. A repeated start or blind cancel can disrupt remote work.
- Extra check: Race a host restart against a cancel request and prove no unrelated process receives the signal.

- Decision: 2026-12-19, the first integrated check is story 96. Disconnect the orchestrator from a host double, collect one result after restart and inspect the cancel trace during an outage.
- Decision: 2026-12-19, story 96. The worker owns execution and reports to Plotroom. Plotroom records job identity, polls for and collects results, and guards cancellation. It launches nothing (C1–C4, C7, C11, AD-8, AD-12, AD-14, AD-15, AD-17).
