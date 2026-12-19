# Tracker write-list for the larger setup retrospectives

**Published · 2026-12-19.** Nine follow-ups were approved for filing and implementation.
Each linked tree ticket has one unassigned GitHub issue in the backlog. C1 and J1 are
children of the two open epics in milestone 2. The other seven are standalone.
E1 awaits a policy decision. V1 and V2 require separately authorized environments.
Those three remain unpublished candidates.
The [original write-list](write-list-2026-12-19-a-larger-setup.md) covers the delivered work.

## Epic decisions

| Epic and retrospective | Verdict | Follow-up disposition |
|---|---|---|
| [#505 · GitHub reads](epic-github-at-scale/epic-github-at-scale-retrospective.md) | accepted-with-open-items | Published G1 and G2. Defer V1. |
| [#506 · Textual conflicts](epic-textual-conflicts/epic-textual-conflicts-retrospective.md) | rejected | Hold for C1 (#536). Defer V1. |
| [#507 · Lane activity](epic-lane-activity/epic-lane-activity-retrospective.md) | accepted-with-open-items | Defer V2. |
| [#508 · Stacked trains](epic-stacked-trains/epic-stacked-trains-retrospective.md) | accepted-with-open-items | Published T1, T2 and I1. |
| [#509 · Item evidence](epic-item-evidence/epic-item-evidence-retrospective.md) | accepted-with-open-items | Defer E1 and V2. |
| [#510 · Remote jobs](epic-remote-jobs/epic-remote-jobs-retrospective.md) | rejected | Hold for J1 (#537). Defer V2. |
| [#511 · Decision log](epic-decision-log/epic-decision-log-retrospective.md) | accepted-with-open-items | Published D1. Defer V2. |

The [initiative](../initiative-a-larger-setup.md) stays in progress. Its integrated
fixture worked, but two restart scenarios broke the guarantees for R3 and R8.
Recheck those epics after remediation before deciding milestone closure.
The completed standalone [port story](../../backlog/story-fix-explain-how-to-change-a-busy-listen-port.md)
has no epic. [PR #523](https://github.com/mgd43b/plotroom/pull/523) covers the collision and
discovery fixtures. [#521](https://github.com/mgd43b/plotroom/issues/521#issuecomment-7875858003)
reports normal binding after upgrade, with the collision diagnostic tested in fixtures.

## Tickets and remaining candidates

| Entry | Type | Title | Parent | Blocked by | Type and risk labels | Tree | GitHub |
|---|---|---|---|---|---|---|---|
| [C1](#c1) | Bug | Revalidate conflict advice after reenabling the mirror | [#506](https://github.com/mgd43b/plotroom/issues/506) | — | `bug`, `risk:high` | [101.107](epic-textual-conflicts/tickets/bug-revalidate-conflict-advice-after-reenabling-the-mirror.md) | [#536](https://github.com/mgd43b/plotroom/issues/536) |
| [J1](#j1) | Bug | Preserve outstanding worker dispatches when tracking is disabled | [#510](https://github.com/mgd43b/plotroom/issues/510) | — | `bug`, `risk:high` | [105.108](epic-remote-jobs/tickets/bug-preserve-outstanding-worker-dispatches-when-tracking-is-disabled.md) | [#537](https://github.com/mgd43b/plotroom/issues/537) |
| [G1](#g1) | Bug | Keep capability failures visible until the affected read recovers | Backlog | — | `bug`, `risk:medium` | [109](../../backlog/bug-keep-capability-failures-visible-until-the-affected-read-recovers.md) | [#538](https://github.com/mgd43b/plotroom/issues/538) |
| [G2](#g2) | Bug | Preserve the board when capability details exceed its budget | Backlog | — | `bug`, `risk:medium` | [110](../../backlog/bug-preserve-the-board-when-capability-details-exceed-its-budget.md) | [#539](https://github.com/mgd43b/plotroom/issues/539) |
| [T1](#t1) | Story | Check the destination of a delayed train hold | Backlog | — | `story`, `risk:high` | [111](../../backlog/story-check-the-destination-of-a-delayed-train-hold.md) | [#540](https://github.com/mgd43b/plotroom/issues/540) |
| [T2](#t2) | Spike | Check queue recovery with incomplete member observations | Backlog | — | `spike`, `risk:medium` | [112](../../backlog/spike-check-queue-recovery-with-incomplete-member-observations.md) | [#541](https://github.com/mgd43b/plotroom/issues/541) |
| [E1](#e1) | Story | Define whether owner retirement invalidates existing proof | Backlog | Policy decision | `story`, `risk:medium` | — | Unpublished |
| [D1](#d1) | Story | Bound mixed decision and ask histories | Backlog | — | `story`, `risk:medium` | [113](../../backlog/story-bound-mixed-decision-and-ask-histories.md) | [#542](https://github.com/mgd43b/plotroom/issues/542) |
| [I1](#i1) | Story | Preserve the integrated reconnect scenario in CI | Backlog | — | `story`, `risk:medium` | [114](../../backlog/story-preserve-the-integrated-reconnect-scenario-in-ci.md) | [#543](https://github.com/mgd43b/plotroom/issues/543) |
| [V1](#v1) | Story | Measure enabled GitHub reads, conflicts and queue advice | Backlog | C1 and authorized environment | `story`, `risk:high` | — | Unpublished |
| [V2](#v2) | Story | Verify enabled worker and ledger workflows | Backlog | J1 for jobs and authorized environment | `story`, `risk:high` | — | Unpublished |
| [P1](#p1) | Bug | Identify rejected GitHub deployment status values | Backlog | — | `bug`, `risk:medium` | [115](../../backlog/bug-identify-rejected-github-deployment-status-values.md) | [#544](https://github.com/mgd43b/plotroom/issues/544) |

## Proposed build lanes

Build the tickets in each row sequentially in one PR. The nine have no unmet prerequisites.
The original stories and fixtures are already on main, so the tickets have empty `after`
lists. E1, V1 and V2 have no build lane. Paths start at `src/plotroom/` except tests.

| Lane | Tickets in build order | File claims |
|---|---|---|
| A · Conflicts and trains | C1, T1, T2 | `core/{conflicts,trains,github}.py`, `adapters/store_sqlite/{conflicts,trains}_sql.py`, `app/runtime.py`, `adapters/switchboard.py`, `tests/test_{conflicts,trains,switchboard}.py` |
| B · Jobs, decisions and reconnect | J1, D1, I1 | `core/{remote_jobs,decision_log,asks,human_queue}.py`, `ports/store.py`, `adapters/store_sqlite/{store,ledger_sql,remote_jobs_sql,decision_log_sql,asks_sql,human_queue_sql}.py`, `adapters/mcp/server.py`, `tests/test_{remote_job*,archive_settle,decision_log*,larger_setup_reconnect}.py` |
| C · GitHub reads and board | G1, G2, P1 | `adapters/github/{enterprise,read,scale,deployments}.py`, `core/{snapshot,reports}.py`, `tests/test_{github_ghes*,github_scale*,snapshot,deploy_status}.py` |

Coordinate edits to `core/ledger.py` and `core/unit_of_work.py` between A and B.
A takes comparison startup and train publication first. B can prepare isolated tests,
then take the shared files for job guards and bounded histories after A hands them off.
Keep any T2 unwind edits behind T1 in lane A. I1 adds `tests/test_larger_setup_reconnect.py`
and imports the existing doubles without editing the other lanes' fixtures.

## Follow-up details

### C1

Using the #506 reproduction, cover both a clean result that becomes a conflict and a conflict
that becomes clean. Reenable comparisons with trains enabled and unchanged candidate sets.
Require the new head and tip to be checked before reusing advice at assignment, `next` or
the gate. Preserve existing landing receipts through another restart.

### J1

Using the #510 reproduction, remove the last target while a start or cancellation awaits
its outcome. Check both archive paths. Preserve the obligation without dispatching disabled
work. Restore the target, reconcile the original identity exactly once and then allow archive.
Include a project that never enabled jobs.

### G1

Reproduce a field error in one scale batch followed by a successful unrelated batch.
Preserve the first diagnosis until that read recovers. Contrast generic REST 400 and 410
responses with proven version failures, without exposing provider messages. Verify that
a missing field still blocks only the affected verdict. See the #505 diagnostic finding.

### G2

Exercise `render_snapshot` with the 256-token minimum, an active lane and multiple GHES
failures. A summary must fit and signal omitted detail. The #505 probe exceeded the budget
even without a lane, using 404 responses for Actions runs, workflows, jobs and artifacts,
Git trees and blobs, check runs, annotations, sub-issues and milestones.

### T1

Fail a train for a lane sharing a worker, then archive the lane or change its route before
delivery. Verify that only the intended session receives a hold or that the orchestrator
gets a routing item. Across restart preserve one logical hold per failed candidate and PR.

### T2

Trace whether normal polling, migration or partial recovery can make an admitted train
member incomplete. Repeat the #508 unwind with the member restored. If reachable, retain
the unresolved member for review or requeue it once when eligible. Otherwise document the
invariant and cover it at the reader boundary.

### E1

Choose whether an archived owner with an unchanged route leaves the recorded pass valid
or requires fresh proof. Test that choice through restart and reassignment, including
the receipt's provenance, visible owner and outstanding request count.

### D1

Measure list size and pending-ask processing with a large mix of copies and references.
Define ordering and bounded retrieval. Verify no skipped entries, duplicate reminders,
worker visibility or change to full-copy citation and settlement rules.

### I1

Turn the combined probe below into a committed fixture. Include SHA enrichment after
restart, the smallest supported board budget and role-specific pages. Keep the currently
separate small-budget, queue, scale and evidence tests.

### V1

With separate authorization and a representative GHES installation, check both credential
types, versions, pagination, real REST and GraphQL charges and a full 150-PR comparison
cycle. Measure board responsiveness under dense conflicts. Compare advice with a queue
observer, including changed tips and delayed landings. Simulate writes only in a fixture.

### V2

On an authorized set of test workers, exercise a protected claim, missed pickup, keyed
retry and recovery, then compare owner requests and returned gaps after release. Use a
worker-owned disposable job for disconnect and cancellation checks. Use synthetic log
entries to compare references, full copies and private search. Retain only sanitized
counts and outcomes. Neither verification proposal authorizes live changes or paid runs.

### P1

The live comparison on a private consumer repository surfaced a pre-existing warning on
every poll, affecting about ten status rows per poll. The message was
`GitHub deployment status row was invalid: unsupported deployment state`.
Neither [the reader](../../../src/plotroom/adapters/github/deployments.py) nor
[the validator](../../../src/plotroom/core/reports.py) changed between `ef608d3` and `22c3348`.

- `_poll_statuses` reads `/deployments/{id}/statuses`. `_status_event` passes the exact
  string to `deploy_fields`. It accepts all seven [documented REST status values](https://docs.github.com/en/rest/deployments/statuses)
  (`error`, `failure`, `inactive`, `in_progress`, `pending`, `queued`, `success`).
  No documented REST status is missing.
- GitHub's [GraphQL deployment enums](https://docs.github.com/en/graphql/reference/deployments#deploymentstatusstate)
  also include `WAITING` for a status. A direct probe confirmed that `waiting` is rejected.
  The broader `DeploymentState` adds `abandoned`, `active` and `destroyed` in lowercase
  equivalents. Those also fail the validator, but describe deployments rather than status
  rows. None is confirmed as the live value.
- `_Rejects.report` groups by reason and count. It omits the value, so the log cannot
  identify which string arrived or how many distinct deployments it affected. Obtain
  a sanitized state histogram or a minimal response fixture before deciding how to
  handle unknown and nonterminal values. Check repeat polling and valid adjacent rows.
  First make the warning name the rejected state safely so the cause can be confirmed.
  Then accept or deliberately ignore each real GitHub state and document why.

## Verification record

The seven headless reviews used the epic folders listed in `tickets.toml`. The worktree
had no active initiative configured, so the explicit initiative path supplied the order.
All nine epic plans and the standalone plan were built. GitHub lists #512–#521 as
completed. The linked release comments describe one comparison on a private consumer
repository from 0.10.1 to 0.11.0 without the new settings. The ledger was backed up
before migration from 0032 to 0039. Board counts were consistent with ongoing work,
polls used about 82 requests per cycle, 51 webhook deliveries verified, and a head with
seven pending checks still received `REFUSE` with `checks_pending`. The comments are
summaries. They do not supply a separate before-and-after transcript for every story call.

At `22c3348`, Python 3.14.10 passed 455 focused cases in the following suites. The
dependency check passed as well. All runtime probes used temporary storage and doubles.

```sh
uv run --frozen python -m pytest -q tests/test_{github_ghes*,github_scale*,claim_activity*,pickup*,trains,conflicts,evidence*,remote_job*,decision_log*,migrations}.py
uv run --frozen python tests/depcheck.py
```

### Combined reconnect probe

The one-off run used the `test_github_scale.rig` host with 150 PRs, `test_trains.QueueDouble`
and train limits, `test_conflicts.Mirror` with one queue-only collision, and
`test_evidence.Source` on one migrated ledger. The doubles used a common repository
and project identity. A local check was routed to the tests worker for the waiting lane's
item. PRs 2 and 149 passed together. PR 3 collided only with their candidate.

After one simulated write, the probe saved the merged members without their merge SHAs
and advanced the projected default tip. It reopened the ledger, supplied both SHAs,
confirmed ancestry and repeated the observations across a second reopen. The train
reported `landed` and each member had one `gated` observation. The two role-specific
items retained their IDs. The landing was read from train status and events. The
following measurements use `core/snapshot.py`'s serialized reply estimate.

| Recipient | Open item checked | Count after each reopen | Snapshot tokens | Filtered next tokens | Budget per reply |
|---|---|---|---|---|---|
| Waiting worker | `remerge_now` | 1 | 845 | 211 | 2,000 |
| Evidence owner | `evidence_request` | 1 | 376 | 198 | 2,000 |

The probe used the core renderers and injected merge observations. It did not test a
real GHES host, queue or fleet. The separate transport fixtures cover HTTP and stdio.

### Review scope

The plan ranges overlap. The history pre-pass measured first-parent merges, with no
binary changes or paths found only in merge totals. Each PR's first-parent diff isolated
the feature from adjacent work. Nested merges were not all measured independently.
The reviews checked the [architecture rules](../../initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md#invariants--rules)
and used adversarial, edge-case and verification-gap checks across the feature diffs.
The import graph grew from 733 to 908 internal edges between `ef608d3` and `22c3348`.
Both trees passed the dependency rules. A syntax-tree comparison of changed source
files found no identical function bodies spanning 11 or more lines. It cannot rule
out similar logic written differently.
