---
epic: epic-lane-activity
date: 2026-12-19
verdict: accepted-with-open-items
criteria: declared
headless: true
---

# Lane activity and pickup retrospective

## Epic summary

[Epic 102](epic-lane-activity.md) · [#507](https://github.com/mgd43b/plotroom/issues/507) · 0.11.0 at `22c3348`

| Story | Build record | Merged PR | Plan range | Release witness |
|---|---|---|---|---|
| [102.92](tickets/story-keep-claims-while-work-continues.md) | [Plan](tickets/story-keep-claims-while-work-continues-plan.md) | [#527](https://github.com/mgd43b/plotroom/pull/527) | `caa95ef..614d520` | [#515](https://github.com/mgd43b/plotroom/issues/515#issuecomment-7875855014) |
| [102.93](tickets/story-track-urgent-pickup-and-stopped-workers.md) | [Plan](tickets/story-track-urgent-pickup-and-stopped-workers-plan.md) | [#529](https://github.com/mgd43b/plotroom/pull/529) | `614d520..e3158d4` | [#516](https://github.com/mgd43b/plotroom/issues/516#issuecomment-7875855532) |

At intake every listed plan was `built` and every story was in `review`. No tickets were pending.
Ranges start at the recorded baseline and end at the next baseline or the inferred final merge.
Use each PR's first-parent diff to separate concurrent work. No separate run folders or session
logs were available, so this review draws no conclusions about session behavior.

## Findings

- **R1 · accept.** `core/claim_activity.py` associates typed reports with the bound item.
  `claim_release.py` (321 lines) joins items sharing paths, checks branch freshness and
  open PRs, and rechecks the complete proposal inside `confirm_release`. The worker veto
  survives a restart. Only the owner or orchestrator can confirm. See `test_claim_activity.py`,
  `test_claim_activity_github.py` and `test_claim_activity_ledger.py:141–333` for concurrent
  updates, audit replay, aliases and the remaining assignment holds.
- **R2 · accept.** `core/pickup.py` (349 lines) separates delivery leases and pickup receipts.
  `pickup_stops.py` tracks a heartbeat gap independently of watcher count. The two features
  share lane identity without making an urgent send a claim release. Revisions 0034 and 0036
  leave old claims unmapped and ordinary sends without deadlines. Train revision 0035 landed
  between them, as recorded in the story 93 plan.
- **Identity edge · accept the declared role boundary.** `lane_binding.session_scope`
  allows a worker with one lane and no checkout to act by role. `pickup.owns_worker_lane`
  requires an explicit binding for a declared shared worker. Story 93 explicitly requires
  the stricter rule for pickup. The two commands prove different things. Preserve the
  distinction when changing either check.

## Behavior verification

In a temporary `test_pickup.project`, the owning worker claimed an item and reported
unpushed work. With a 10-second pickup deadline and a 30-second heartbeat window, advancing
31 seconds and reconciling twice across restart left one `missed_pickup` and one
`worker_stopped` with unchanged IDs. The original lane still held the item.
The runtime tick in `test_pickup_storage.py:129–156` also retained the path claim and
cleared the stop on a fresh heartbeat.

`test_pickup.py:151–424` checks both channels, late pickup, bounded retries, lease expiry,
transfer and an active watcher. Its independent-deadlines case releases an unrelated path.
The #515 and #516 comments report no proposed or actual release and no ordinary-send
deadline with `claim_quiet_seconds` and `[pickup]` absent. The live check did not exercise
shared sessions across a fleet.

The [verification record](../write-list-2026-12-19-retrospective-candidates.md#verification-record) gives the shared fixture scope,
release comparison and limits of the live evidence.

## Previous-retro follow-through

At `22c3348`, the preceding epic (`epic-textual-conflicts`) had no retrospective on main.
There were no earlier action items to verify. This batch proposes all seven sets together.

## Action items

- [V2](../write-list-2026-12-19-retrospective-candidates.md#v2) — Verification lane to compare keyed retries, recovery and ownership on authorized separate workers.

## Decision records

Story 92 (`bb6e242`) and story 93 (`13572e2`) implement the approved confirmation and retry rules directly. Neither adds a new grant of authority. No separate decision record proposed.

## Acceptance verdict

**accepted-with-open-items** against the declared criteria. Structured evidence, release receipts, same-key retries and one alert per stop episode meet both requirements. Fleet behavior remains a verification candidate.

## Open questions

Will the real delivery channels preserve the same key through a shared-worker outage?

## Assumptions

The headless run used the explicit folder `-H tickets/epic-lane-activity` under the initiative for #507.
The machine verdict is `accepted-with-open-items`. There was no human override.
The release witness covers compatibility with the options absent. Enabled checks used fixtures only.
Scope approval is pending for V2. No decision record was written.
