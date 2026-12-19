---
id: 92
type: story
title: "Keep claims while work continues"
parent: epic-lane-activity
covers: [R1]
after: ["100.89", "100.90"]
refined: true
hitl: false
risk: high
tracker_id: "515"
remote: "https://github.com/mgd43b/plotroom/issues/515"
tracker_status: review
status: built
---

# Keep claims while work continues

## Description

A lane holds path globs with a reason until release or archive. Work-item assignment has a separate hold, and idle_worker filters assigned items. lane_update reports lane status but supplies no quiet-window policy. A nondefault branch push can be ignored by today's webhook classifier.

Link claims and assignment holds to evidence and expose only genuinely free work.

## Requirements

1. **Bind evidence to the right item** (R1)
   **Given** a lane with two items, mapped claims and a configurable quiet window
   **When** a fake clock advances with only one of a confirmed branch push, a new branch commit, a status heartbeat or message with a structured ID for that item or an open PR from the branch
   **Then** each signal alone keeps the matching claim live. An open PR protects it throughout its lifetime. Old replays, unrelated messages and a sibling lane's reports cannot reset the clock.
2. **Trust observations** (R1)
   **Given** missed or duplicated webhooks and a branch without an open PR
   **When** a signed hint arrives or the interval poll runs
   **Then** confirm branch activity from the API under the rate budget even without hints. Count only typed item IDs for messages and heartbeats. A body-only mention has no effect. Missing or stale evidence sources and ambiguous legacy links hold the claim.
3. **Protect local work** (R1)
   **Given** the bound worker reports unpushed work for the item
   **When** the quiet window passes without any remote evidence, including across restart
   **Then** no release or reassignment is allowed until that lane clears the local report. Recheck at release, including concurrent updates.
4. **Propose release without expiring the claim** (R1)
   **Given** complete observations, no veto and no evidence for the entire window
   **When** the first eligible tick runs
   **Then** open a single release proposal. Repeated ticks and restarts leave ownership intact. Only the owning lane or the orchestrator can confirm. Recheck evidence at confirmation and refuse if activity resumed. A duplicate confirmation releases at most once. Preserve an audit record naming the item, lane, paths, window, evidence checked, last observations, time and actor.
5. **Offer only free work** (R1)
   **Given** one item still held, one free and one released
   **When** next lists assignable work and lane_start tries to claim it
   **Then** only free or fully released ready items are offered. Reconcile assignment and path holds atomically, including issue aliases. Releasing a path alone never frees an unfinished assignment. Unmerged lanes, open checklist steps and missing checklists still block a second owner until proper release or archive. A claim shared by multiple items stays live while any linked item has evidence. Keep unrelated board alerts visible.
6. **Leave the window off** (R1)
   **Given** an existing project with no quiet window
   **When** ticks pass
   **Then** no proposal or eligibility change occurs.

Verify: Advance a fake clock across the quiet window with each signal, then inspect the audit record and assignment eligibility.

**Verified when** the fixture tests pass in CI and, after release, the verification lane records the version and a before-and-after check on a live small github.com setup with the feature off. Compare claims, overlaps, assignment refusals and idle suggestions with the window absent.

## Boundaries

- This feature defaults to off. A small github.com setup works unchanged without new settings. The configured rule cannot archive lanes, rewrite tickets or treat prose as consent. A push hint alone cannot extend a claim under AD-19. Share typed activity with 93 independently of release proposals.
- Ledger migration — yes. Record claim-to-item links, last observations, local vetoes and release history. Never infer stale state for unmapped existing rows.
- Ship one feature PR with tests, a short section in docs/ and the README status update. Include a migration note and test backup and upgrade of an existing ledger.

## References

- parent — _bmad-output/initiative-a-larger-setup/tickets/epic-lane-activity/epic-lane-activity.md, Requirements R1
- guide — docs/tools.md, claims and next
- ownership — _bmad-output/initiative-orchestration-control-plane/tickets/epic-claims-and-overlaps/epic-claims-and-overlaps.md, R4

## Notes

- Decision: 2026-12-19, approved lane order. Prepare separate fixtures only until 91 lands. Take the shared writer, migration and lane files from that head.

- Decision: On 2026-12-19, the coordinator asked “Approve the list with all six recommended options?” Matt answered “Yes, all recommended”. A quiet claim produces a proposal. Only its owner or the orchestrator can confirm release. Claims never expire automatically. Only structured fields count as item mentions. Never match message bodies (C1, C4, C7, AD-2, AD-8, Claims and overlaps R4).
- Risk: high. An incorrect release can give unfinished work to two lanes.
- Extra check: Race a heartbeat against confirmation while two orchestrators request the same item.
