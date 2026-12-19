---
tracker_id: "511"
remote: "https://github.com/mgd43b/plotroom/issues/511"
tracker_status: done
status: done
type: epic
title: "External decision log references"
parent: initiative-a-larger-setup
covers: [R9]
sources:
  - _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md
companions:
  - _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md
after: [epic-github-at-scale]
refined: true
risk: high
---

# External decision log references

## Description

Both tools require local text and validate GitHub citations. Add distinct project-scoped reference-only records that never imply approval or verified words.

## Outcome

An orchestrator can find an authoritative external entry without mistaking its location for verified words.

## Requirements

- R1 (parent R9) — Support distinct reference-only records for decisions and asks, without approval or verified words. Keep full copies by default.

## Constraints

C1, C6, C7, C13, C15 and AD-6, AD-8, Human words apply in particular. Each feature defaults to off and leaves a small github.com setup unchanged. Ledger migration for 97 — yes.

## Acceptance

**Given** a configured log entry
**When** both tools return its location
**Then** the response distinguishes a link from verified human words.

## Done when

- Both tools resolve project-scoped entry IDs as distinct reference-only records.
- Existing decisions, ask checks, search and GitHub citation refusals survive upgrade.
- **Verified when** all listed checks pass, the release record includes the live small github.com comparison with the feature off, and the retrospective records the verdict and follow-ups.

## Boundaries

Owns reference storage and rendering. No content fetch, approval inference or second decision log service.

## References

- parent — _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md, R9
- architecture — _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md, Invariants & Rules

## Notes

- Risk: high. A pointer could be mistaken for verified human approval.
- Extra check: Compare authorized and worker search results after reindexing a mixed ledger of links and full copies.

- Decision: 2026-12-19, the first integrated check is story 97. Resolve path and URL entries in a temporary project and compare the ledger, search and ask state with full-copy mode.
- Decision: 2026-12-19, story 97. Add a distinct reference-only record to decide and ask. It implies no approval and never counts as verified words. Full copies retain verbatim checks (C6, R18, R19, R28, AD-6, AD-8, Human words).
