---
type: initiative
title: "A larger setup"
parent: none
sources:
  - _bmad-output/initiative-orchestration-control-plane/initiative-orchestration-control-plane.md
companions:
  - _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md
after: []
risk: high
---

# A larger setup

## Description

A larger setup has dozens of worker lanes on several machines, several orchestrating sessions, GitHub Enterprise Server, more than 100 open PRs and a stacked merge queue. Today the gate refuses above 17 open PRs and GitHub App authentication is tied to github.com. The dated request items below identify the intake sections. The linked baseline supplies existing rules. The following extensions are drafts for review. No new authority is granted here.

## Outcome

Orchestrators can choose compatible work, recover after a disconnect and account for a landing and its outstanding evidence from one project ledger.

## Requirements

- R1 (request item 1, 2026-12-19) — Route all GitHub-backed tools through a project’s trusted REST, GraphQL and web bases, with PAT or App credentials, version reporting and early detection of missing capabilities.
- R2 (request item 2, 2026-12-19) — Refresh 150 open PRs within a configured budget. Report spend, avoid unchanged detail reads and replace the population veto with evidence checks in the enabled mode.
- R3 (request item 3, 2026-12-19) — Predict text conflicts against the default branch, other PRs and queue candidates. Warn at assignment, in next and at the gate, then prompt each waiting PR once per landing.
- R4 (request item 4, 2026-12-19) — Keep claims alive on branch or lane evidence, honor unpushed work, audit quiet-window releases under the chosen authority and suggest only free work.
- R5 (request item 5, 2026-12-19) — Track urgent pickup separately from transport, escalate missed deadlines under the chosen retry or transfer policy and report stopped workers.
- R6 (request item 6, 2026-12-19) — Record bounded trains and their exact tested bases, allow only fresh passing candidates under the chosen landing authority, and unwind failures with holds.
- R7 (request item 7, 2026-12-19) — Track owner, environment and minimum release for each required receipt. Route requests on release, return gaps and report a pass only for complete evidence.
- R8 (request item 8, 2026-12-19) — Recover detached jobs and collect results after disconnect under the chosen execution boundary. Refuse cancellation without fresh liveness.
- R9 (request item 9, 2026-12-19) — Resolve external log references for decisions and asks under the chosen record policy while keeping full copies by default.

## Constraints

- The orchestration control plane's C1–C15 and architecture spine apply throughout. Record any approved exception in the affected requirements and architecture before implementation. A blocked option never becomes permission by default.
- Every feature defaults to off. A small github.com setup needs no configuration change. No mandatory external service, new credential store or separate hosted build.
- Keep the single project writer, typed inputs, role checks, replay-safe actions, bounded views and one GitHub projection. Test new tools over both transports. Keep all schema revisions on one Alembic chain with backup and upgrade coverage.
- Each feature gets one implementation PR with tests, a short section in docs/, a README status update and a migration note for schema or default changes.

## Acceptance

**Given** a custom GitHub host double, 150 open PRs and a stacked queue fixture
**When** a train lands and the orchestrator reconnects
**Then** the board shows the observed landing, waiting lanes and outstanding evidence once within its rendering budget.

## Done when

- Both GitHub credentials work on the custom-base double and the 150-PR trace shows budget compliance and zero detail calls for unchanged PRs.
- A conflicting candidate, a stopped worker and a failed train each reach the correct recipient once across restart. No stale train lands.
- Release, job and decision fixtures recover their records without unauthorized writes or invented approvals.
- **Verified when** the integrated checks pass and each shipped feature has a release witness on a live small github.com setup with the feature off. Compare the same calls before and after upgrade and record the version and outcome without private details.

## Boundaries

- One inbox owns GitHub intake. The merge controller owns the fixed rules. Claims and overlaps owns path checks. The new epics extend these surfaces without replacing their owners.
- Server and ledger owns identity and the writer. Triggers owns worker delivery. Briefs and checklists, Guardrails, The human's queue and Search retain their existing completion, routing, citation and visibility rules.
- The ticket tree, GitHub and session managers remain authoritative. No deployment, paid run, production change or additional daemon is part of this plan. The independent port diagnostic is backlog 98.
- First integrated path goes from a custom-base poll to a budgeted verdict, then through candidate comparison to a simulated train landing and the waiting lane's prompt.

## References

- baseline — _bmad-output/initiative-orchestration-control-plane/initiative-orchestration-control-plane.md, Requirements and Constraints
- architecture — _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md, AD-1 through AD-19 and Consistency Conventions
- review — _bmad-output/initiative-a-larger-setup/tickets/write-list-2026-12-19-a-larger-setup.md, choices and lane order

## Notes

- Risk: high. A wrong host or landing decision can expose credentials or land an untested commit.
- Extra check: Replay an interrupted upgrade with two projects and confirm that a failed migration leaves the healthy project usable and isolated.

- Decision: 2026-12-19, draft a separate initiative. The existing eleven epics have their own delivery checks. A larger setup adds a different scale target and unsettled authority boundaries. Reuse the existing server as the platform baseline and leave the active initiative intact.
- Decision: 2026-12-19, number the build stories 89–97 in request order and group the two GitHub changes and the two lane activity changes by their shared contracts. The other five outcomes can be accepted independently. Port guidance is a standalone fix.
- Open question: Matt chooses the options in stories 89, 92, 93, 94, 96 and 97 before those builds. The coordinator reviews the entire write-list before any tracker changes.
