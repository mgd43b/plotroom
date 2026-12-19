---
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

Path claims and lane assignments have separate lifetimes. Link them to evidence and expose only genuinely free work. Transport receipts and wait counts cannot prove pickup or worker health. Track deadlines, lane receipts and stop episodes.

## Outcome

An orchestrator can distinguish active claims, missed messages and stopped workers across several machines.

## Requirements

- R1 (parent R4) — Keep claims alive on branch or lane evidence, honor unpushed work, audit quiet-window releases under the chosen authority and suggest only free work.
- R2 (parent R5) — Track urgent pickup separately from transport, escalate missed deadlines under the chosen retry or transfer policy and report stopped workers.

## Constraints

C1, C4, C5, C7, C12 and AD-2, AD-8, AD-10, AD-14, AD-18 apply in particular. Each feature defaults to off and leaves a small github.com setup unchanged. Ledger migration for 92 — yes. Ledger migration for 93 — yes.

## Acceptance

**Given** a protected claim and an urgent message
**When** the pickup deadline passes during a heartbeat gap
**Then** the orchestrator sees both conditions and no unauthorized transfer occurs.

## Done when

- Each evidence source protects the right claim. Quiet claims follow the selected release policy with a durable record.
- A replay cannot double an escalation or transfer. A stopped lane is visible independently of a missing watcher.
- **Verified when** all listed checks pass, the release record includes the live small github.com comparison with both features off, and the retrospective records the verdict and follow-ups.

## Boundaries

Owns structured lane activity, item holds and delivery state. Uses existing channels without changing Switchboard or choosing an owner from prose.

## References

- parent — _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md, R4, R5
- architecture — _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md, Invariants & Rules

## Notes

- Risk: high. An incorrect release can give unfinished work to two lanes. Duplicate delivery or reassignment can start competing work.
- Extra check: Expire an unrelated claim during pickup and verify no other lane's deadline changes.

- Decision: 2026-12-19, the first integrated check is story 92. Advance a fake clock across the quiet window with each signal, then inspect the audit record and assignment eligibility. Story 93 then reuses its item and heartbeat identities.
- Open question: 92 (C1, C4, C7, AD-2, AD-8 and Claims and overlaps R4). Propose release for explicit owner or orchestrator action (recommended), or authorize automatic expiry under a fixed opt-in policy and amend the writer rules. Use structured item mentions (recommended), or amend AD-2 to allow matching message bodies.
- Open question: 93 (C1, C4, C7, AD-8, AD-10 and AD-15). Allow keyed retries and propose a transfer to the orchestrator (recommended), or authorize automatic transfer to a configured backup under amended ownership rules.
