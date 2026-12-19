---
id: 90
type: story
title: "Refresh 150 open PRs within budget"
parent: epic-github-at-scale
covers: [R2]
after: [89]
refined: true
hitl: false
risk: high
tracker_id: "513"
remote: "https://github.com/mgd43b/plotroom/issues/513"
tracker_status: review
status: built
---

# Refresh 150 open PRs within budget

## Description

The poller already walks 100 per page, reconciles periodically, uses ETags to confirm pages within a walk and rotates 17 open and two terminal detail targets. With more than 17 open PRs the gate separately refuses every PR with `detail_capacity_exceeded`. The rate policy already protects a reserve and logs cycle counts (Refs #355). Signed deliveries already wake targeted reads.

Reuse host-scoped observations across refreshes and judge each PR on current evidence.

## Requirements

1. **Prove the refresh budget** (R2)
   **Given** 150 open PRs across pages on the custom-base double, a completed initial walk and a fixed, documented request and provider budget set before the test
   **When** a scheduled refresh runs with changes on both pages and no webhooks
   **Then** it completes within budget and accounts for all 150. Unchanged PRs cost zero individual detail requests, including conditional ones. Assert counts from the transport trace, including an entirely unchanged cycle.
2. **Invalidate just affected evidence** (R2)
   **Given** cached ETags scoped by project, host and page and batched summaries for heads, bases and checks
   **When** a head changes, the base moves, or a check changes without a list change
   **Then** If-None-Match revalidates pages across cycles. A 304 reuses only the facts it validates. Read affected details, including any independently changed review or gate inputs. Missing validators or incomplete pages require reconciliation, never fabricated freshness.
3. **Judge the pinned PR** (R2)
   **Given** 150 open PRs and an otherwise passing fresh head
   **When** both event evaluation and a pinned merge_gate read run
   **Then** population alone no longer refuses. Stale, incomplete or moved evidence still refuses. Branch updates, terminal enrichment, merge audit and pending JUnit reads cannot starve.
4. **Respect the floor** (R2)
   **Given** cold start, partial refresh, a burst of signed hints, a lost hint and a cooldown
   **When** the budget runs low and later resets
   **Then** report completed and deferred work, calls including 304s, REST spend and GraphQL cost separately per refresh, distinguishing on-demand reads and unknown costs. Preserve rate_floor, the quarter-floor reserve, saved holds, due-poll priority and fair resumption. Wake never uses the reserve. Polling alone converges.
5. **Keep the old policy available** (R2)
   **Given** scale mode off
   **When** the count crosses 17
   **Then** the current rotation, refusal and rate protections still apply.

Verify: Compare cold, unchanged and changed 150-PR request traces with an explicit budget and inspect a pinned verdict.

**Verified when** the fixture tests pass in CI and, after release, the verification lane records the version and a before-and-after check on a live small github.com setup with the feature off. Compare poll summaries, PR detail and a fresh gate verdict under the existing rate settings.

## Boundaries

- This feature defaults to off. A small github.com setup works unchanged without new settings. The new mode uses 89's host contract on either host. No mandatory webhook or second projection. C5, C9, AD-11, AD-16 and AD-19 apply.
- Ledger migration — no. Keep validators disposable and retain the restart walk and existing durable cursors and holds.
- Ship one feature PR with tests, a short section in docs/ and the README status update.

## References

- parent — _bmad-output/initiative-a-larger-setup/tickets/epic-github-at-scale/epic-github-at-scale.md, Requirements R2
- guide — docs/features.md, Local merge readiness and Wake polling from GitHub webhooks
- budget — docs/running.md, Keep GitHub's rate limit for your other tools

## Notes

- Risk: high. Stale evidence could make a failing PR look safe.
- Extra check: Replay a force-push between listing and detail completion and check both automatic and on-demand verdicts.
