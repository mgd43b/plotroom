---
id: 93
type: story
title: "Track urgent pickup and stopped workers"
parent: epic-lane-activity
covers: [R2]
after: ["100.89", "100.90", 92]
refined: true
hitl: false
risk: high
tracker_id: "516"
remote: "https://github.com/mgd43b/plotroom/issues/516"
tracker_status: review
status: built
---

# Track urgent pickup and stopped workers

## Description

Switchboard acknowledges durable intake. The Claude drain marks outbox delivery done. Board ack handles items. None confirms worker pickup. watcher_not_running counts roles waiting for changes, so it cannot detect a worker crash.

Track deadlines, keyed retries, reassignment proposals, lane receipts and stop episodes.

## Requirements

1. **Acknowledge pickup** (R2)
   **Given** an urgent send with a pickup deadline and stable message and lane IDs on either channel
   **When** the addressed lane explicitly acknowledges before the deadline
   **Then** record pickup once and suppress escalation across restarts. Require an explicit message and lane match. Reject missing, ambiguous or mismatched lane bindings for shared workers. A self-reported checkout is not proof of identity. Transport receipts, outbox_done and board ack cannot substitute.
2. **Miss the deadline** (R2)
   **Given** an urgent message without timely pickup, including one still awaiting delivery
   **When** the first tick at or after the deadline runs, followed by retries and replay
   **Then** open exactly one orchestrator item per missed message. A pickup at or after the deadline still records the miss even before the next tick. Late pickup updates that item and stops outstanding retries without undoing an explicit orchestrator decision.
3. **Retry delivery and propose reassignment** (R2)
   **Given** a configured escalation policy and a still-current owner
   **When** pickup is overdue
   **Then** retry delivery automatically with bounded attempts under the same logical key. Deduplicate effects across restart. Offer reassignment to the orchestrator on the existing item. Neither timeouts nor exhausted retries change the owner or release claims. An ambiguous route leaves the item actionable.
4. **Detect a stop** (R2)
   **Given** a monitored lane with a heartbeat deadline or a structured crash or safety stop
   **When** the first tick detects a gap or the stop report commits
   **Then** raise one stopped-worker item for the orchestrator immediately, even with an active watcher. Repeated ticks and restarts do not duplicate it. Recovery clears the episode and a later stop can raise another. Never restart a safety-stopped job automatically.
5. **Preserve ordinary sends** (R2)
   **Given** no urgency or monitoring configured
   **When** a normal send is delivered
   **Then** the current channel and watcher behavior is unchanged.

Verify: Exercise Switchboard and drain doubles with a fake clock, missed pickup, recovery and a shared worker.

**Verified when** the fixture tests pass in CI and, after release, the verification lane records the version and a before-and-after check on a live small github.com setup with the feature off. Compare an ordinary lane notice, board acknowledgment and watcher behavior without monitoring.

## Boundaries

- This feature defaults to off. A small github.com setup works unchanged without new settings. Use 92's typed heartbeat independently of its quiet window. No Switchboard protocol change, cross-lane pickup or new trigger action. C5, C12, AD-14 and AD-18 apply.
- Ledger migration — yes. Persist deadlines, pickup, retry and stop episodes by project, lane and message. Prior sends acquire no deadline.
- Ship one feature PR with tests, a short section in docs/ and the README status update. Include a migration note and test backup and upgrade of an existing ledger.

## References

- parent — _bmad-output/initiative-a-larger-setup/tickets/epic-lane-activity/epic-lane-activity.md, Requirements R2
- guide — docs/lane-merge-notices.md, routes
- workers — docs/running.md, Share one worker token between lane sessions

## Notes

- Decision: 2026-12-19, approved lane order. Hand off shared integration files and the runtime to 94 after landing.

- Decision: On 2026-12-19, the coordinator asked “Approve the list with all six recommended options?” Matt answered “Yes, all recommended”. Retry delivery automatically under a stable key. Propose reassignment to the orchestrator and never transfer ownership automatically (C1, C4, C7, AD-8, AD-10, AD-15).
- Risk: high. Duplicate delivery or reassignment can start competing work.
- Extra check: Replay a late pickup after an orchestrator-approved transfer and verify the new lane and its claims stay intact.
