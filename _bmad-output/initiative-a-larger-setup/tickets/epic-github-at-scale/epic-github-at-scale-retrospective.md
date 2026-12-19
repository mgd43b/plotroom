---
epic: epic-github-at-scale
date: 2026-12-19
verdict: accepted-with-open-items
criteria: declared
headless: true
---

# GitHub reads for a larger setup retrospective

## Epic summary

[Epic 100](epic-github-at-scale.md) · [#505](https://github.com/mgd43b/plotroom/issues/505) · 0.11.0 at `22c3348`

| Story | Build record | Merged PR | Plan range | Release witness |
|---|---|---|---|---|
| [100.89](tickets/story-connect-one-project-to-github-enterprise-server.md) | [Plan](tickets/story-connect-one-project-to-github-enterprise-server-plan.md) | [#524](https://github.com/mgd43b/plotroom/pull/524) | `ef608d3..ad2a97b` | [#512](https://github.com/mgd43b/plotroom/issues/512#issuecomment-7875853274) |
| [100.90](tickets/story-refresh-150-open-prs-within-budget.md) | [Plan](tickets/story-refresh-150-open-prs-within-budget-plan.md) | [#525](https://github.com/mgd43b/plotroom/pull/525) | `ad2a97b..caa95ef` | [#513](https://github.com/mgd43b/plotroom/issues/513#issuecomment-7875853807) |

At intake every listed plan was `built` and every story was in `review`. No tickets were pending.
Ranges start at the recorded baseline and end at the next baseline or the inferred final merge.
Use each PR's first-parent diff to separate concurrent work. No separate run folders or session
logs were available, so this review draws no conclusions about session behavior.

## Findings

- **R1 · accept the host boundary.** `adapters/github/enterprise.py` derives the three bases.
  `GitHubReadClient._read` checks the destination. `test_github_ghes_tools.py::test_enterprise_tools`
  runs the tool suite with environment, file and reference PATs and an App. The origin binding,
  redirect, renewal and capability cases in `test_github_ghes.py` cover restart and failures.
- **R2 · accept the budget result.** `ScalePoll` (560-line `adapters/github/scale.py`) checks
  independent summaries before reusing details. Both changes extend the same reader. A list 304
  alone cannot renew checks. `test_github_scale.py` covers changed heads, stale pins, missing
  evidence, cooldowns and the old 17-PR policy. No schema change.
- **Diagnostics · defer G1.** `GitHubEnterprise.observe` labels every REST 400 or 410 as a
  version problem. Scale queries use only owner and name, so `read.py` gives all batches the
  same empty PR scope. A successful batch can clear a previous batch's field error. The
  affected PR still refuses in `test_alias_error_affects_one_pr`. Keep diagnostic recovery
  scoped as carefully as evidence reuse.
- **Rendering · defer G2.** `core/snapshot.py:161–187` includes capabilities before the size
  check. Ten simultaneous endpoint failures exceeded the minimum budget in a local render.
  The poll compaction test in `test_github_scale_work.py` covers a different field.

## Behavior verification

Story 90's trace in PR #525 gives requests, REST units and GraphQL points respectively.

| Cycle for 150 PRs | Measured | Ceiling set in advance | Individual PR reads |
|---|---|---|---|
| Cold | 2,443 / 2,262 / 210 | 4,000 / 4,000 / 500 | 150 |
| One head change per page | 59 / 40 / 34 | 100 / 70 / 150 | 2 |
| Unchanged | 26 / 8 / 30 | 50 / 20 / 150 | 0 |

`test_150_open` checks automatic and pinned `MERGE` for PR 150. The combined run reproduced
the cold and unchanged counts and passed a two-member train. The double sets its own costs.
The minimum-budget probe supplied ten 404s to `GitHubEnterprise.observe` and rendered a
150-PR summary at 256 tokens. It returned `unavailable`.

The #512 and #513 witnesses report unchanged api.github.com polling and a pending-check
refusal without `ghes_origin` or `scale_mode`. They do not itemize every link or PR detail.
No real GHES host or enabled high-volume installation was measured.

The [verification record](../write-list-2026-12-19-retrospective-candidates.md#verification-record) gives the shared fixture scope,
release comparison and limits of the live evidence.

## Previous-retro follow-through

This is the first epic in [tree order](../tickets.toml). There was no earlier retrospective to check.

## Action items

- [G1](../write-list-2026-12-19-retrospective-candidates.md#g1) — GitHub reader maintainer to test mixed batches and distinguish ambiguous HTTP failures.
- [G2](../write-list-2026-12-19-retrospective-candidates.md#g2) — Board maintainer to retain a bounded capability summary on a small board.
- [V1](../write-list-2026-12-19-retrospective-candidates.md#v1) — Verification lane to measure enabled reads and provider costs on an authorized host.

## Decision records

The story 89 plan and `4d2cec0` require a fresh project for a changed origin. That boundary follows the explicit trust requirement. The story 90 validators are disposable. Neither calls for a separate decision record.

## Acceptance verdict

**accepted-with-open-items** against the declared criteria. The custom host served both credentials and met the 150-PR budget. The diagnostic gaps affect the explanation and small-board display of failures. No passing verdict from incomplete evidence was observed.

## Open questions

How closely do the synthetic GraphQL costs match a representative GHES installation?

## Assumptions

The headless run used the explicit folder `-H tickets/epic-github-at-scale` under the initiative for #505.
The machine verdict is `accepted-with-open-items`. There was no human override.
The release witness covers compatibility with the options absent. Enabled checks used fixtures only.
Scope approval is pending for G1, G2, V1. No decision record was written.
