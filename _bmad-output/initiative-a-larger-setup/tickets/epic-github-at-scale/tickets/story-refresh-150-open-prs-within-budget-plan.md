---
title: Refresh 150 open PRs within budget
type: feature
ticket: 90
created: '2026-12-19'
status: built
baseline_revision: 'ad2a97b68336d2d254086ad93c1b385b2122ae5c'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick, adversarial]
review_loop_iteration: 0
context: [AGENTS.md, _bmad-output/initiative-a-larger-setup/tickets/epic-github-at-scale/tickets/story-refresh-150-open-prs-within-budget.md]
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

A busy project pays for repeated detail reads and cannot get a passing verdict above 17 open PRs. Offer opt-in scale polling with conditional list pages, independent batched observations, targeted detail reads and visible cost. Judge each PR on its own current evidence.

## Boundaries & Constraints

Keep one projection and writer, host-bound credentials, periodic reconciliation and a full restart walk. Preserve floor, reserve, cooldown, wake ordering and main CI priority. No migration, mandatory webhooks, live project access or release. An absent setting preserves current behavior.

## I/O & Edge-Case Matrix

| Input | Expected behavior | Failure handling |
|---|---|---|
| Authenticated list 304 | Reuse that exact page | Reject unsolicited 304, reconcile missing validators |
| Unchanged list, changed review or check | Read affected details | Refuse partial or moving evidence |
| Cold or interrupted cycle | Resume fairly from saved attempts | Report deferral, obey saved holds |
| 18 open, defaults | Rotate 17 and refuse on capacity | Keep normal rate controls |

</frozen-after-approval>

## Code Map

- Under src/plotroom, app/config.py builds GatePolicy and app/serve.py binds one project budget, enterprise origin and reader. adapters/github/__init__.py owns PullRequestFetcher, cursor walks, wake admission and cycle reporting.
- adapters/github/read.py handles bounded REST and GraphQL responses. budget.py separates scheduled and on-demand calls. core/ledger.py supplies diagnostics to core/snapshot.py.
- adapters/github/details.py reads main and CI first, then grouped heads and per-PR details. Preserve terminal selection, held and unread JUnit, merge audit and gate-only passes. Use open_pulls through the writer for the full population.
- core/merge_gate.py evaluates both event and pinned snapshots. Ledger reconciles after writes, so avoid transient approval between individual reads. Keep live confirmation and local recheck.

## Tasks & Acceptance

- [x] Add failing tests in tests/test_github_scale*.py with a custom HTTPS double and fixed budgets. Allow 4,000 requests and REST units and 500 GraphQL points cold, 100 requests, 70 REST units and 150 points with two changed PRs, 50 requests, 20 REST units and 150 points steady. Count the actual trace including confirmations.
- [x] Wire scale_mode in app/config.py and guard the capacity rule in core/merge_gate.py. Guard incomplete evidence through core/ledger.py.
- [x] Add project-local page validators and independent bounded summaries in adapters/github. Integrate reuse and fair retries in details.py, including head and base checks before accepting detail work.
- [x] Measure requests, 304s, REST and GraphQL cost, unknowns and progress in budget.py and expose in the poll log and snapshot.
- [x] Document configuration, tradeoffs and budget in README.md and docs/running.md. Update only story status fields.

### Acceptance criteria

1. Given 150 open PRs, when refreshing without deliveries, then changed and unchanged traces stay within budget and unchanged PRs need no individual calls.
2. Given cached pages, when checks, reviews, heads or bases move, then only validated facts survive and affected details refresh.
3. Given a fresh passing head, when both gate paths run, then a large population permits a verdict and a force-push or incomplete evidence refuses.
4. Given low capacity or a cooldown, when work resumes, then deferred reads progress, spend is visible by caller and wake cannot take the reserve.
5. Given no new settings, when open PRs cross 17, then the old rotation, veto and floor apply.

## Implementation Notes

The project reader keeps validators in memory. Scheduled checks use aliases for ten PRs at a time, compare complete connections, and bind confirmed facts to the projection's resource generations. No ledger migration is needed. The gate still verifies a pinned request live. A cycle reports scheduled, webhook and on-demand usage separately.

The first fixture failed before the new policy existed. The default configuration test uses github.com through a mock transport and the existing merge settings. Additional cases exercise missed deliveries, a signed burst, a force-push, branch update eligibility, a terminal audit and pending JUnit work.

Further checks cover foreign links on both 200 and 304 pages, a changed head behind a stale list validator, and small snapshot budgets. Preserve the default GraphQL selections unless scale mode is enabled. The existing CI and label readers retain node IDs for cross-checking only in scale mode.

## Plan Change Log

## Review Triage Log

Quick and adversarial inspection produced 12 patch findings (four high and eight medium), including independent reports of two defects.

| Review | Verdict | Evidence and correction |
|---|---|---|
| Quick | High | Same-name attempts can trade conclusions. Check each run's node identity and app against the detail read. |
| Quick | High | An authorized label can be reapplied by someone else. Verify event identity and actor against the timeline. |
| Quick | Medium | Legacy statuses and review evidence forced repeated full reads. Retain validated inputs and restrict reuse to evidence the summary covers. |
| Quick | Medium | A stable non-default base was always deferred. Separate validation for reuse from eligibility for a verdict. |
| Quick | Medium | One refreshed sibling advances shared generations. Corroborate the shared records before carrying them forward. |
| Quick | Medium | An earlier last link can identify a full final page. Honor that link when deciding to probe. |
| Quick | Medium | A floor stop skipped the main report. Publish the verdict without optional log reads. |
| Quick | High | Concurrent calls could both spend the last unit. Enforce the floor across overlapping REST requests. |
| Adversarial | Medium | Mixed 200 and 304 pages can end on a multiple of 100. Cover this with a real last link. |
| Adversarial | Medium | A late cutoff could repeat the same summary prefix. Rotate work across interrupted cycles. |
| Adversarial | Medium | A single alias error discarded healthy neighbors. Separate scoped errors from whole-query failures. |
| Adversarial | High | Aggregate outcomes lose the run and status publisher. Match both provider identities before reuse. |

The first PR review identified two more cases, both patched.

| Verdict | Route | Evidence and correction |
|---|---|---|
| Medium | Patch | A PR can report an older base while a current comparison covers the tip. Track both SHAs and require the comparison to match main. |
| Medium | Patch | GraphQL can lack a numeric publisher. Accept only a uniquely matching status node with an identified REST creator and matching state. |

## Verification

Use fixtures and temporary directories only. Never access user Plotroom configuration or any running daemon. The implementation handoff ends with local checks, leaving staging, review, commits and all remote operations to the build lane. Use rtk proxy for shell commands.

Run uv run python -m pytest tests/test_github_scale*.py, then the full suite with -n 4 --dist worksteal, Ruff lint and format, Pyright and tests/depcheck.py. Review adversarially before publication. Check CI and review threads. After release the verification lane compares default github.com polling, PR detail and gate verdicts.

Python 3.14 passed 3,663 tests in the full local run. After the stale-validator recovery change, 421 targeted cases passed, including all 31 scale cases. Ruff, formatting, Pyright, dependency checks and diff checks passed. Both batch query variants validated against the published github.com and GHES 3.21 schemas. No findings were deferred.

| Trace | Calls | REST units | GraphQL points | 304s | PRs read individually |
|---|---:|---:|---:|---:|---:|
| Cold | 2,443 | 2,262 | 210 | 1 | 150 |
| Two changes | 59 | 40 | 34 | 1 | 2 |
| Unchanged | 26 | 8 | 30 | 3 | 0 |

All three cycles completed 150 PRs. Both the automatic and pinned verdicts passed for PR 150. The live comparison remains a post-release check.

The two PR review cases failed before the corrections. Afterward 361 focused tests passed, including the scale tests, status reader, controller, gate, rate floor and review policy. Pyright, Ruff, formatting and dependency checks passed.
