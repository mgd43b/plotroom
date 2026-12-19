---
epic: epic-item-evidence
date: 2026-12-19
verdict: accepted-with-open-items
criteria: declared
headless: true
---

# Evidence for each work item retrospective

## Epic summary

[Epic 104](epic-item-evidence.md) · [#509](https://github.com/mgd43b/plotroom/issues/509) · 0.11.0 at `22c3348`

| Story | Build record | Merged PR | Plan range | Release witness |
|---|---|---|---|---|
| [104.95](tickets/story-track-evidence-by-work-item-and-release.md) | [Plan](tickets/story-track-evidence-by-work-item-and-release-plan.md) | [#530](https://github.com/mgd43b/plotroom/pull/530) | `0d3c780..feb0c41` | [#518](https://github.com/mgd43b/plotroom/issues/518#issuecomment-7875856548) |

At intake every listed plan was `built` and every story was in `review`. No tickets were pending.
Ranges start at the recorded baseline and end at the next baseline or the inferred final merge.
Use each PR's first-parent diff to separate concurrent work. No separate run folders or session
logs were available, so this review draws no conclusions about session behavior.

## Findings

- **R1 · accept eligibility and routing.** `core/evidence.py` (539 lines) keeps policy,
  versioned checks and owner receipts separate from PR checklists. `Evidence.observe`
  uses configured release order. `test_evidence.py:134–192,340–371,492–537` checks
  minimum versions, mixed environments, newly eligible requests, restart, supersession
  and owner changes. Revision 0037 carries forward checklists without creating proof.
- **R1 · accept correction and replay.** `Evidence.record` rejects an older sequence or an
  incomparable replacement. `test_failure_after_pass_survives_replay_and_returns_to_assignment`
  verifies the failure reason, reference, destination and correction. Only complete current
  proof passes. `test_pass_does_not_complete_checklist_or_authorize_actions` checks the
  boundary with the existing checklist.
- **Owner retirement · defer E1.** `Evidence.status` uses `_owner` for current availability
  and `_state` for receipt validity. Retirement alone leaves the route string intact.
  Distinguish loss of a contact from reassignment when defining the lifetime of proof.

## Behavior verification

The combined restart check preserved one outstanding local request for the tests worker.
In an isolated `test_evidence.session`, a local check passed and then its owning lane
archived. After reconciliation the status still said `passed`, with `owner` null and the
original receipt intact. A route change is different. The rerouting fixture retires the
obsolete request and checks the new lane.

The #518 witness reports unchanged checklists and run reports without `[evidence]`.
Release eligibility used fixture observations only. The deployment poll warning has
a separate intake path and supplies no evidence receipt.

The [verification record](../write-list-2026-12-19-retrospective-candidates.md#verification-record) gives the shared fixture scope,
release comparison and limits of the live evidence.

## Previous-retro follow-through

At `22c3348`, the preceding epic (`epic-stacked-trains`) had no retrospective on main.
There were no earlier action items to verify. This batch proposes all seven sets together.

## Action items

- [E1](../write-list-2026-12-19-retrospective-candidates.md#e1) — Product owner to decide whether a valid receipt survives owner retirement, then have the evidence maintainer test that rule.
- [V2](../write-list-2026-12-19-retrospective-candidates.md#v2) — Verification lane to inspect owner requests and returned gaps in a controlled multi-worker trial.

## Decision records

The story 95 plan and `aa1ed6e` make release order explicit and reuse existing routes. This follows the ticket’s ban on inferring order from strings. No separate decision record proposed.

## Acceptance verdict

**accepted-with-open-items** against the declared criteria. The release matrix routes only newly eligible work and a later failure reopens a gap. The archived-owner case retained a valid receipt under the same route. The criteria do not require retirement alone to revoke it.

## Open questions

Should archiving an owner invalidate a previously valid receipt before the route changes?

## Assumptions

The headless run used the explicit folder `-H tickets/epic-item-evidence` under the initiative for #509.
The machine verdict is `accepted-with-open-items`. There was no human override.
The release witness covers compatibility with the options absent. Enabled checks used fixtures only.
Scope approval is pending for E1, V2. No decision record was written.
