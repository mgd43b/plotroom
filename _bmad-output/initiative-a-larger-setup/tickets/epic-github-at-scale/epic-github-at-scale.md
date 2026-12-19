---
tracker_id: "505"
remote: "https://github.com/mgd43b/plotroom/issues/505"
tracker_status: done
status: done
type: epic
title: "GitHub reads for a larger setup"
parent: initiative-a-larger-setup
covers: [R1, R2]
sources:
  - _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md
companions:
  - _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md
after: []
refined: true
risk: high
---

# GitHub reads for a larger setup

## Description

Only api.github.com and loopback PAT fixtures pass validation. Require REST, GraphQL and web URLs to share one explicitly trusted HTTPS GHES origin. Bind credentials to that host and check its capabilities. The gate refuses above 17 even though reads rotate. Reuse host-scoped observations across refreshes and judge each PR on current evidence.

## Outcome

Projects can use a trusted GitHub Enterprise Server (GHES) origin and refresh more than 100 PRs without weakening the merge gate.

## Requirements

- R1 (parent R1) — Route all GitHub-backed tools through one explicitly trusted HTTPS GHES origin per project for REST, GraphQL and web links, with PAT or App credentials, version reporting and early detection of missing capabilities.
- R2 (parent R2) — Refresh 150 open PRs within a configured budget. Report spend, avoid unchanged detail reads and replace the population veto with evidence checks in the enabled mode.

## Constraints

C2, C5, C9, C13 and AD-12, AD-16, AD-19 apply in particular. Each feature defaults to off and leaves a small github.com setup unchanged. Neither 89 nor 90 needs a ledger schema migration.

## Acceptance

**Given** a GHES double serving 150 PRs
**When** the project refreshes and evaluates a fresh head
**Then** the tool suite uses the trusted host within budget and population alone cannot veto the head.

## Done when

- A custom-base test double serves the full tool suite with PAT and App authentication.
- A 150-PR refresh stays within budget and fresh evidence permits a verdict above 17.
- **Verified when** all listed checks pass, the release record includes the live small github.com comparison with both features off, and the retrospective records the verdict and follow-ups.

## Boundaries

Owns host validation, capability reporting, incremental reads and budget accounting. Supplies one projection to every later epic. No live GitHub writes.

## References

- parent — _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md, R1, R2
- architecture — _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md, Invariants & Rules

## Notes

- Risk: high. A misdirected token exposes a repository. Stale evidence could make a failing PR look safe.
- Extra check: Reject a cross-host page link during a 150-PR cycle and confirm the other project's budget and evidence stay isolated.

- Decision: 2026-12-19, the first integrated check is story 89. Run all GitHub tools against custom HTTPS paths with both credentials and inspect every destination. Story 90 then reuses its host-scoped reads.
- Decision: 2026-12-19, story 89. Trust only one explicitly configured HTTPS GHES origin per project for REST, GraphQL and web bases. Bind credentials to that host and reject arbitrary API URLs (C2, C13, AD-12).
