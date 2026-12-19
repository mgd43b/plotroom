---
epic: epic-stacked-trains
date: 2026-12-19
verdict: accepted-with-open-items
criteria: declared
headless: true
---

# Stacked trains at the merge gate retrospective

## Epic summary

[Epic 103](epic-stacked-trains.md) · [#508](https://github.com/mgd43b/plotroom/issues/508) · 0.11.0 at `22c3348`

| Story | Build record | Merged PR | Plan range | Release witness |
|---|---|---|---|---|
| [103.94](tickets/story-gate-stacked-trains-on-the-tested-tip.md) | [Plan](tickets/story-gate-stacked-trains-on-the-tested-tip-plan.md) | [#528](https://github.com/mgd43b/plotroom/pull/528) | `6ca9ca0..0d3c780` | [#517](https://github.com/mgd43b/plotroom/issues/517#issuecomment-7875856049) |

At intake every listed plan was `built` and every story was in `review`. No tickets were pending.
Ranges start at the recorded baseline and end at the next baseline or the inferred final merge.
Use each PR's first-parent diff to separate concurrent work. No separate run folders or session
logs were available, so this review draws no conclusions about session behavior.

## Findings

- **R1 · accept the gate.** `core/trains.py` (533 lines) separates immutable pins, queue
  transitions and the fixture interface. `Ledger.train_gate` confirms each member and
  rechecks in the writer. Only an injected queue can compare and advance both pins.
  `test_trains.py:179–272,317–431,696–818` covers limits, forged results, changed tips,
  stale offers, red main and freeze checks. Revision 0035 follows claims in #527.
- **R1 · accept unwind for complete observations.** `TrainQueue.record` invalidates descendants
  in submission order. `test_failed_ancestor_replays_once_and_preserves_independent_train`
  checks waiting members 1, 3 and 4, one keyed hold for 2 and no change on replay.
  `conflict_candidates` feeds active stacks to the shared monitor. Candidate changes and
  withdrawal are covered in `test_trains.py:432–499,726–764`. The separate C1 defect occurs
  with unchanged candidate sets at startup.
- **Delivery edge · defer T1.** `TrainQueue._remove` puts the lane in message text but
  addresses the worker. `app/runtime.py:522–554` looks up the current route at dispatch.
  Unlike urgent pickup, a train hold has no structured lane check then. A shared route or
  changed destination deserves an explicit test before relying on session-level delivery.
- **Incomplete projection · defer T2.** `_remove` writes `closed` for an incomplete
  nonculprit. `trains_sql.py` selects only queued members for waiting. A synthetic incomplete
  row exposed the distinction. `core/github.py::_project_pull` normally saves complete rows.
  There is no evidence here that the normal list poll produces this state.

## Behavior verification

The combined 150-PR check produced one simulated write for members 2 and 149. Both merged
observations initially lacked a SHA. After restart and enrichment each had one `gated` event,
the train was `landed` and the waiting lane received one prompt. Replay preserved those counts.

In a separate `test_trains.stack` probe two lanes shared one routed worker. The failure
produced a single worker send naming the correct lane in text and no review item. Injecting
`complete=False` for member 3 before unwind, then restoring its open row, left only 1 and 4
waiting. This probe bypassed the normal pull reader.

The #517 comparison reports unchanged single-PR advice with both limits absent. Landing is
fixture-only by design. No live merge queue was used or authorized to write.

The [verification record](../write-list-2026-12-19-retrospective-candidates.md#verification-record) gives the shared fixture scope,
release comparison and limits of the live evidence.

## Previous-retro follow-through

At `22c3348`, the preceding epic (`epic-lane-activity`) had no retrospective on main.
There were no earlier action items to verify. This batch proposes all seven sets together.

## Action items

- [T1](../write-list-2026-12-19-retrospective-candidates.md#t1) — Queue maintainer to exercise shared workers and route changes between failure and hold delivery.
- [T2](../write-list-2026-12-19-retrospective-candidates.md#t2) — Queue maintainer to establish reachability of incomplete members and test recovery if supported.
- [I1](../write-list-2026-12-19-retrospective-candidates.md#i1) — Integration test maintainer to preserve the combined delayed-SHA and board checks.

## Decision records

The story 94 plan and `4800fe5` implement the explicit fixture-only landing boundary. No separate decision record proposed.

## Acceptance verdict

**accepted-with-open-items** against the declared criteria. The declared queue double passes the exact-tip, failed-parent, keyed hold and candidate-feed tests. The additional probes concern dispatch after a route change and a projection state injected outside the reader. Neither demonstrated a stale landing.

## Open questions

Can a supported projection transition mark a previously complete train member incomplete?

## Assumptions

The headless run used the explicit folder `-H tickets/epic-stacked-trains` under the initiative for #508.
The machine verdict is `accepted-with-open-items`. There was no human override.
The release witness covers compatibility with the options absent. Enabled checks used fixtures only.
Scope approval is pending for T1, T2, I1. No decision record was written.
