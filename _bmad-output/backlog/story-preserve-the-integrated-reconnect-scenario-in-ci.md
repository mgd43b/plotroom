---
id: 114
type: story
title: "Preserve the integrated reconnect scenario in CI"
parent: none
covers: []
after: []
refined: true
hitl: false
risk: medium
tracker_id: "543"
remote: "https://github.com/mgd43b/plotroom/issues/543"
tracker_status: review
status: built
---

# Preserve the integrated reconnect scenario in CI

## Description

The combined reconnect check ran once outside CI. Preserve it as a deterministic fixture that checks train landing, conflict prompts and evidence routing on one migrated ledger.

## Reproduction

1. At `22c3348`, combine the 150-PR scale host, queue double and train limits, mirror and evidence source under one project and repository. Route a local check for the waiting lane's item to the tests worker.
2. Pass PRs 2 and 149 together. PR 3 conflicts only with their combined candidate. Simulate one queue write, observe both members merged without merge SHAs and advance the projected default tip.
3. Reopen, supply both SHAs and confirm ancestry. Reopen again and repeat the observations. The probe saw one landed train, one gated event per member and stable role-specific items at 2,000 tokens.

## Requirements

1. **Require delayed evidence**
   **Given** both merged observations still lack a merge SHA
   **When** the tip advances before the first restart
   **Then** the fixture cannot claim a confirmed landing from the tip alone. No second queue write occurs.
2. **Recover exactly once**
   **Given** the original ledger reopens
   **When** both merge SHAs arrive, ancestry is confirmed and the observations replay after the second reopen
   **Then** train status is `landed`, each member has one `gated` event and the queue trace still has exactly one simulated write.
3. **Check each recipient's pages**
   **Given** the waiting worker and evidence owner after each reopen
   **When** each reads its snapshot and follows its filtered `next` pages at 2,000 and 256 tokens per reply
   **Then** each serialized reply fits its budget. The waiting worker finds one `remerge_now` and the owner one `evidence_request`, with stable IDs across reopens and no cross-delivery. Check IDs across pages even when details are omitted.

**Verified when** the combined fixture runs in normal CI and asserts the write count, train status, event counts, recipient IDs and serialized reply budgets at both sizes.

## Boundaries

Keep the separate small-budget, queue, scale and evidence tests. Use temporary storage, injected observations and doubles only. No live provider, queue or worker access.

## References

- parent — none
- retrospective — _bmad-output/initiative-a-larger-setup/tickets/epic-stacked-trains/epic-stacked-trains-retrospective.md, Findings and Behavior verification
- write-list — _bmad-output/initiative-a-larger-setup/tickets/write-list-2026-12-19-retrospective-candidates.md, I1 and Combined reconnect probe

## Notes

- Risk: medium. Independent suites can miss a duplicate landing or a lost item during recovery.
