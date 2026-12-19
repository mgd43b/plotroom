---
epic: epic-textual-conflicts
date: 2026-12-19
verdict: rejected
criteria: declared
headless: true
---

# Textual conflicts before landing retrospective

## Epic summary

[Epic 101](epic-textual-conflicts.md) · [#506](https://github.com/mgd43b/plotroom/issues/506) · 0.11.0 at `22c3348`

| Story | Build record | Merged PR | Plan range | Release witness |
|---|---|---|---|---|
| [101.91](tickets/story-predict-textual-conflicts-and-prompt-the-waiting-lane.md) | [Plan](tickets/story-predict-textual-conflicts-and-prompt-the-waiting-lane-plan.md) | [#526](https://github.com/mgd43b/plotroom/pull/526) | `caa95ef..6ca9ca0` | [#514](https://github.com/mgd43b/plotroom/issues/514#issuecomment-7875854389) |

At intake every listed plan was `built` and every story was in `review`. No tickets were pending.
Ranges start at the recorded baseline and end at the next baseline or the inferred final merge.
Use each PR's first-parent diff to separate concurrent work. No separate run folders or session
logs were available, so this review draws no conclusions about session behavior.

## Findings

- **R1 · accept the normal comparison and delivery paths.** `core/conflicts.py` separates
  the Git port from the writer. It checks pins again before saving, then verifies ancestry
  before raising `remerge_now`. Migration 0033 persists links and delivery keys.
  `test_conflicts.py:139–351` exercises same-file clean edits, collisions, unknown results,
  assignment, board warnings, gate details, stale work and delayed merges. The real train
  feed in `test_trains.py:432–579` replaces the early candidate double.
- **R1 · address C1 before acceptance.** With trains enabled, `Ledger.initialize_overlaps`
  leaves candidate publication to `UnitOfWork.publish_train_candidates`. Equal candidate sets
  leave the comparison refresh flag clear. `conflicts_sql.py:123–131` returns cached results
  by PR pair and `ConflictMonitor._batch` skips those keys. Old comparisons can survive a
  changed head. The guard in `conflicts_sql.prune` works only when reconciliation runs.
  Include feature toggles in the existing stale-answer regression.
- **Scale · defer V1.** The story 91 plan reports 11,325 unique comparisons in 354 passes
  and no new calls on repeat. `test_exact_cache_moves_bounded_work_and_pages` exercises
  two batches at 150 PRs. The 298-line core module rebuilds the pair list and loads the
  cache on every pass. A concurrency ceiling of four alone gives no latency measurement.

## Behavior verification

Using `test_trains.board` and `test_conflicts.Mirror` with a common fixture repository,
keep train tracking on and the candidate set empty. Cache conflicts for PR 1 against the tip
and PR 2. Reopen without the mirror and poll a new head for PR 1 (`sha(77)` instead of
`sha(1)`). Restore the mirror and refresh. The stored head had changed, but the mirror
received zero calls and both old conflicts still appeared in gate detail. With these new
pins the double would return clean.

In the combined landing check, the queue-only collision gave one prompt for PR 3 through
two reopens. The #514 witness reports unchanged gate decisions and no comparisons with
`conflict_mirror` absent. No enabled comparison ran against a live queue.

The [verification record](../write-list-2026-12-19-retrospective-candidates.md#verification-record) gives the shared fixture scope,
release comparison and limits of the live evidence.

## Previous-retro follow-through

At `22c3348`, the preceding epic (`epic-github-at-scale`) had no retrospective on main.
There were no earlier action items to verify. This batch proposes all seven sets together.

## Action items

- [C1](../write-list-2026-12-19-retrospective-candidates.md#c1) — Conflict monitor maintainer to invalidate stale comparisons on startup and test both directions of a result change before closure.
- [V1](../write-list-2026-12-19-retrospective-candidates.md#v1) — Verification lane to measure a full comparison cycle and board responsiveness under load.

## Decision records

The story 91 plan and `43699f6` preserve the existing read-only adapter boundary and writer receipts. No separate decision record proposed.

## Acceptance verdict

**rejected** against the declared criteria. The once-per-landing check passes. The reproduced stale verdict context violates R1 and story 91 criterion 3. A gate user cannot rely on current conflict advice after reenabling the mirror. Keep this epic open until C1 passes.

## Open questions

No scope question blocks diagnosis. The missing evidence is a passing restart regression for the changed head.

## Assumptions

The headless run used the explicit folder `-H tickets/epic-textual-conflicts` under the initiative for #506.
The machine verdict is `rejected`. There was no human override.
The release witness covers compatibility with the options absent. Enabled checks used fixtures only.
Scope approval is pending for C1, V1. No decision record was written.
