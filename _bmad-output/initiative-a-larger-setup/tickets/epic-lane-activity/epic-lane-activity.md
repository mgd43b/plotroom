---
tracker_id: "507"
remote: "https://github.com/mgd43b/plotroom/issues/507"
tracker_status: done
status: done
type: epic
title: "Lane activity and pickup"
parent: initiative-a-larger-setup
covers: [R4, R5]
sources:
  - _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md
companions:
  - _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md
after: [epic-github-at-scale]
refined: true
risk: high
---

# Lane activity and pickup

## Description

Path claims and lane assignments have separate lifetimes. Use structured evidence, propose release of quiet claims and expose only genuinely free work. Transport receipts and wait counts cannot prove pickup or worker health. Track deadlines, keyed retries, reassignment proposals, lane receipts and stop episodes.

## Outcome

An orchestrator can distinguish active claims, missed messages and stopped workers across several machines.

## Requirements

- R1 (parent R4) — Keep claims alive on branch or lane evidence, honor unpushed work, propose release after a quiet window, audit owner or orchestrator confirmation and suggest only free work.
- R2 (parent R5) — Track urgent pickup separately from transport, retry delivery automatically under a key, propose reassignment to the orchestrator and report stopped workers.

## Constraints

C1, C4, C5, C7, C12 and AD-2, AD-8, AD-10, AD-14, AD-18 apply in particular. Each feature defaults to off and leaves a small github.com setup unchanged. Ledger migration for 92 — yes. Ledger migration for 93 — yes.

## Acceptance

**Given** a protected claim and an urgent message
**When** the pickup deadline passes during a heartbeat gap
**Then** the orchestrator sees both conditions and no unauthorized transfer occurs.

## Done when

- Each evidence source protects the right claim. Quiet claims remain held until the owner or orchestrator confirms the proposal. The release is auditable.
- Retries reuse the delivery key. Reassignment remains a proposal to the orchestrator. A stopped lane is visible independently of a missing watcher.
- **Verified when** all listed checks pass, the release record includes the live small github.com comparison with both features off, and the retrospective records the verdict and follow-ups.

## Boundaries

Owns structured lane activity, item holds and delivery state. Uses existing channels without changing Switchboard or choosing an owner from prose.

## References

- parent — _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md, R4, R5
- architecture — _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md, Invariants & Rules

## Notes

- Risk: high. An incorrect release can give unfinished work to two lanes. Duplicate delivery or reassignment can start competing work.
- Extra check: Confirm release of an unrelated claim during pickup and verify no other lane's deadline changes.

- Decision: 2026-12-19, the first integrated check is story 92. Advance a fake clock across the quiet window with each signal, then inspect the audit record and assignment eligibility. Story 93 then reuses its item and heartbeat identities.
- Decision: 2026-12-19, story 92. A quiet claim produces a proposal. Only its owner or the orchestrator can confirm release. Claims never expire automatically. Only structured fields count as item mentions. Never match message bodies (C1, C4, C7, AD-2, AD-8, Claims and overlaps R4).
- Decision: 2026-12-19, story 93. Retry delivery automatically under a stable key. Propose reassignment to the orchestrator and never transfer ownership automatically (C1, C4, C7, AD-8, AD-10, AD-15).
