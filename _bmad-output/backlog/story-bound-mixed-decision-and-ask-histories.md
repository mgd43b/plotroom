---
id: 113
type: story
title: "Bound mixed decision and ask histories"
parent: none
covers: []
after: []
refined: true
hitl: false
risk: medium
tracker_id: "542"
remote: "https://github.com/mgd43b/plotroom/issues/542"
tracker_status: review
status: built
---

# Bound mixed decision and ask histories

## Description

An orchestrator needs predictable access to large histories of full copies and external references. Bound both list retrieval and work on pending asks without losing reminders.

## Reproduction

1. On a temporary ledger at `22c3348`, configure a URL pattern. Record a reference ask and a reference decision for the same entry. Both return `verified=false` and the ask remains pending.
2. Interleave many full copies and references, including tied timestamps, stale asks and settled asks. Inspect both lists and run pending-ask processing.
3. The lists append references after copies and expose no page argument. A pass reads all unsettled reference asks. Measure response sizes and rows read as history grows.

## Requirements

1. **Bound and order both lists**
   **Given** mixed decision and ask histories spanning several pages
   **When** the orchestrator pages through each list, including filtered views
   **Then** document and test the ordering, tie-breaker, page bound and continuation rule. Each matching record appears once. No page requires loading the full history.
2. **Bound pending work**
   **Given** more pending asks than fit in one pass, including due entries near the end
   **When** processing repeats through a restart while earlier entries remain pending
   **Then** each pass stays within a documented work bound, all due entries receive attention and replay issues no duplicate reminder for the same due interval.
3. **Preserve authority**
   **Given** a reference and a full copy for the same external entry
   **When** a worker requests either list or an orchestrator searches, cites or settles an ask
   **Then** workers gain no access. References remain unverified and cannot substitute for full copies. Full-copy citation, private search and settlement checks retain their existing behavior.

**Verified when** CI records fixture sizes, serialized page sizes and rows processed per pass at two history sizes above the bounds. Collected IDs and reminder counts match the expected sets.

## Boundaries

Preserve project isolation, existing filters and the behavior of small histories. No external log fetches.

## References

- parent — none
- retrospective — _bmad-output/initiative-a-larger-setup/tickets/epic-decision-log/epic-decision-log-retrospective.md, Findings and Behavior verification
- write-list — _bmad-output/initiative-a-larger-setup/tickets/write-list-2026-12-19-retrospective-candidates.md, D1

## Notes

- Risk: medium. Unbounded reads can delay pending questions, and unstable pages can hide a decision.
