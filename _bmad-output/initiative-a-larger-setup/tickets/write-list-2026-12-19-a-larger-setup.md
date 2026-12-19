# Write-list for a larger setup, 2026-12-19

**Published and verified on 2026-12-19.** On 2026-12-19, the coordinator asked “Approve the list with all six recommended options?” Matt answered “Yes, all recommended”.

Source — the request for a larger setup, checked against main at `9729fd0`, [the initiative constraints](../../initiative-orchestration-control-plane/initiative-orchestration-control-plane.md#constraints) and [the architecture spine](../../initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md).

## Placement and approved entries

[Milestone 2](https://github.com/mgd43b/plotroom/milestone/2) mirrors [A larger setup](../initiative-a-larger-setup.md) with seven epics and nine stories. The tenth story is standalone. No assignees, edits to existing issues, comments or closures. No changes to drafts 81–82 or entries 87–88. IDs here are tree IDs, independent of GitHub numbers.

The active initiative's eleven epics target the existing control plane. A larger setup introduces a measurable scale target and asks who may release work, merge or execute a job. A separate initiative keeps those decisions out of the approved baseline. The existing platform is the starting point. GHES and refresh share one GitHub reader. Claims and pickup share item and heartbeat identity. The other five outcomes have independent acceptance checks. A busy port affects any setup.

Created parents before children and verified all 17 issue bodies, labels, nine parent links and 24 blocking relationships against the tree. Every issue carries its type, backlog and risk labels. No issue requires the `hitl` label. The port story has no parent or milestone.

| Entry | Issue | Type and title | Risk | after | Change from today | Ledger migration | Decision |
|---|---|---|---|---|---|---|---|
| 100 | [#505](https://github.com/mgd43b/plotroom/issues/505) | Epic · [GitHub reads for a larger setup](epic-github-at-scale/epic-github-at-scale.md) | High | — | Projects can use a trusted GitHub Enterprise Server (GHES) origin and refresh more than 100 PRs without weakening the merge gate. | No | 89 |
| 101 | [#506](https://github.com/mgd43b/plotroom/issues/506) | Epic · [Textual conflicts before landing](epic-textual-conflicts/epic-textual-conflicts.md) | High | 100 | A queue builder and the affected lanes see likely textual conflicts before choosing a candidate. | Yes | — |
| 102 | [#507](https://github.com/mgd43b/plotroom/issues/507) | Epic · [Lane activity and pickup](epic-lane-activity/epic-lane-activity.md) | High | 100 | An orchestrator can distinguish active claims, missed messages and stopped workers across several machines. | Yes | 92, 93 |
| 103 | [#508](https://github.com/mgd43b/plotroom/issues/508) | Epic · [Stacked trains at the merge gate](epic-stacked-trains/epic-stacked-trains.md) | High | 100, 101 | The clerk can tell which tested train is still safe to land and which candidates need another run. | Yes | 94 |
| 104 | [#509](https://github.com/mgd43b/plotroom/issues/509) | Epic · [Evidence for each work item](epic-item-evidence/epic-item-evidence.md) | High | 100 | Owners learn which evidence a release unlocks and lanes see failed checks return as gaps. | Yes | — |
| 105 | [#510](https://github.com/mgd43b/plotroom/issues/510) | Epic · [Durable remote jobs](epic-remote-jobs/epic-remote-jobs.md) | High | 100 | An orchestrator can recover a job after losing its connection without risking a duplicate launch or blind cancellation. | Yes | 96 |
| 106 | [#511](https://github.com/mgd43b/plotroom/issues/511) | Epic · [External decision log references](epic-decision-log/epic-decision-log.md) | High | 100 | An orchestrator can find an authoritative external entry without mistaking its location for verified words. | Yes | 97 |

## Stories in build order

| Entry | Issue | Type and title | Risk | after | Change from today | Ledger migration | Decision |
|---|---|---|---|---|---|---|---|
| 100.89 | [#512](https://github.com/mgd43b/plotroom/issues/512) | Story · [Connect one project to GitHub Enterprise Server](epic-github-at-scale/tickets/story-connect-one-project-to-github-enterprise-server.md) | high | — | Only api.github.com and loopback PAT fixtures pass validation. Require REST, GraphQL and web URLs to share one explicitly trusted HTTPS GHES origin. Bind credentials to that host and check its capabilities. | No | 89 |
| 100.90 | [#513](https://github.com/mgd43b/plotroom/issues/513) | Story · [Refresh 150 open PRs within budget](epic-github-at-scale/tickets/story-refresh-150-open-prs-within-budget.md) | high | 100.89 | The gate refuses above 17 even though reads rotate. Reuse host-scoped observations across refreshes and judge each PR on current evidence. | No | — |
| 101.91 | [#514](https://github.com/mgd43b/plotroom/issues/514) | Story · [Predict textual conflicts and prompt the waiting lane](epic-textual-conflicts/tickets/story-predict-textual-conflicts-and-prompt-the-waiting-lane.md) | high | 100.89, 100.90 | Path overlaps cannot predict a textual merge. Compare pinned PRs, the tip and queued candidates, then notify the waiting lane on landing. | Yes | — |
| 102.92 | [#515](https://github.com/mgd43b/plotroom/issues/515) | Story · [Keep claims while work continues](epic-lane-activity/tickets/story-keep-claims-while-work-continues.md) | high | 100.89, 100.90 | Path claims and lane assignments have separate lifetimes. Use structured evidence, propose release of quiet claims and expose only genuinely free work. | Yes | 92 |
| 102.93 | [#516](https://github.com/mgd43b/plotroom/issues/516) | Story · [Track urgent pickup and stopped workers](epic-lane-activity/tickets/story-track-urgent-pickup-and-stopped-workers.md) | high | 100.89, 100.90, 102.92 | Transport receipts and wait counts cannot prove pickup or worker health. Track deadlines, keyed retries, reassignment proposals, lane receipts and stop episodes. | Yes | 93 |
| 103.94 | [#517](https://github.com/mgd43b/plotroom/issues/517) | Story · [Gate stacked trains on the tested tip](epic-stacked-trains/tickets/story-gate-stacked-trains-on-the-tested-tip.md) | high | 100.89, 100.90, 101.91 | Single-PR verdicts and fixture writes have no train lineage. Track ordered candidates, advise the clerk or orchestrator, reject stale passes and unwind failures. | Yes | 94 |
| 104.95 | [#518](https://github.com/mgd43b/plotroom/issues/518) | Story · [Track evidence by work item and release](epic-item-evidence/tickets/story-track-evidence-by-work-item-and-release.md) | high | 100.89, 100.90 | Checklist steps belong to a PR head. Add independent requirements, owner receipts, gaps and release-based routing per work item. | Yes | — |
| 105.96 | [#519](https://github.com/mgd43b/plotroom/issues/519) | Story · [Recover remote job results after disconnect](epic-remote-jobs/tickets/story-recover-remote-job-results-after-disconnect.md) | high | 100.89, 100.90 | Run reports describe state and budget stops send messages. Track jobs launched by the worker, poll for and collect results, and guard cancellation. | Yes | 96 |
| 106.97 | [#520](https://github.com/mgd43b/plotroom/issues/520) | Story · [Reference an external decision log from decide and ask](epic-decision-log/tickets/story-reference-an-external-decision-log-from-decide-and-ask.md) | high | 100.89, 100.90 | Both tools require local text and validate GitHub citations. Add distinct project-scoped reference-only records that never imply approval or verified words. | Yes | 97 |
| Backlog 98 | [#521](https://github.com/mgd43b/plotroom/issues/521) | Story · [fix: Explain how to change a busy listen port](../../backlog/story-fix-explain-how-to-change-a-busy-listen-port.md) | low | — | The top-level port setting already works but is buried. Surface it during setup and on address-in-use errors. | No | — |

## Approved decisions

- **89.** Trust only one explicitly configured HTTPS GHES origin per project for REST, GraphQL and web bases. Bind credentials to that host and reject arbitrary API URLs (C2, C13, AD-12).
- **92.** A quiet claim produces a proposal. Only its owner or the orchestrator can confirm release. Claims never expire automatically. Only structured fields count as item mentions. Never match message bodies (C1, C4, C7, AD-2, AD-8, Claims and overlaps R4).
- **93.** Retry delivery automatically under a stable key. Propose reassignment to the orchestrator and never transfer ownership automatically (C1, C4, C7, AD-8, AD-10, AD-15).
- **94.** Return train verdicts for clerk or orchestrator execution. Exercise landing only in a fixture. No live atomic writer (C1, C3, C4, R10, R22, AD-8, AD-11, AD-16).
- **96.** The worker owns execution and reports to Plotroom. Plotroom records job identity, polls for and collects results, and guards cancellation. It launches nothing (C1–C4, C7, C11, AD-8, AD-12, AD-14, AD-15, AD-17).
- **97.** Add a distinct reference-only record to decide and ask. It implies no approval and never counts as verified words. Full copies retain verbatim checks (C6, R18, R19, R28, AD-6, AD-8, Human words).

**Existing rules that still fit.** Story 90 preserves polling without webhooks and freshness refusals (C9, AD-19). Story 91 predicts conflicts without changing rule 4 or writing branches (C4, C7, AD-11). Story 95 records evidence without deciding scope, approving deployment or editing work items (C1, C3, C11, AD-17). Story 98 leaves the listener and lock defaults intact (AD-3).

## Build lanes and file claims

One implementation PR per row. Build 89, then 90. Both are requested build prerequisites for 91–97, including work like job tracking that has no runtime need for GHES. Build 91 against a candidate double. Story 94 depends on 91 and connects actual train state. Story 93 depends on 92 for structured activity and ownership checks. Neither queue holds nor evidence routing needs urgent pickup. Remote jobs and log references do not depend on evidence tracking.

**Schedule.** Start the lower number first in each pair and land in numeric order. At most two lanes may work at once. The second lane can prepare isolated fixtures and new modules only. In particular, reserve `core/lanes.py` in batch 3, `app/runtime.py` in batch 4 and `core/run_reports.py` in batch 5 for the first lane. The second takes the shared files after the first PR lands, updates from main and runs integration checks before opening its PR. If isolation is impractical, run the pair serially. Port work can use any free slot and must reserve its shared files separately.

Paths start at `src/plotroom/` except tests and docs. New module names are proposed. Every row reserves `README.md` for its status update. Rows 91–97 also reserve `app/{config,serve}.py`, `core/{catalog,ledger,unit_of_work,next_items}.py`, `adapters/mcp/server.py`, `ports/store.py`, `adapters/store_sqlite/{store,ledger_sql}.py`, the feature's SQL module, `adapters/store_sqlite/migrations/versions/`, `tests/test_migrations.py` and `docs/tools.md`. Serialize these edits, including the migration note and a single Alembic head.

| Batch | Lane | Additional file claims |
|---|---|---|
| 1 | 89 | `app/{config,serve}.py`, `adapters/github/{__init__,app_credential,read,job_logs,junit,kodus_review,ticket_tree}.py`, `core/merge_gate.py`, `tests/test_github_{app,token_ref,refusal}.py`, `docs/{features,secret-manager-reference}.md` |
| 2 | 90 | `app/{config,serve}.py`, `adapters/github/{__init__,details,read,budget,wake}.py`, `adapters/store_sqlite/github_sql.py`, `core/{github,merge_gate,ledger,branch_updates,snapshot}.py`, `tests/test_github_{first_walk,details,rate_floor,webhooks}.py`, `tests/test_merge_gate.py`, `docs/{features,running}.md` |
| 3 | 91 | `ports/conflicts.py`, `adapters/git_conflicts.py`, `core/{conflicts,merge_overlap,pull_overlaps,lanes,merge_gate,lane_merge_notice}.py`, `tests/test_{conflicts,merge_gate,lane_merge_notice}.py`, `docs/features.md` |
| 3 | 92 | `core/{claims,lanes,work_items,intake}.py`, `adapters/github/{webhook,wake,details}.py`, `adapters/store_sqlite/{claims,work_items,lanes}_sql.py`, `tests/test_{claims,claims_e2e,lane_item_release}.py` |
| 4 | 93 | `core/{actions,trigger_actions,bridge,outbox,watchers,lanes}.py`, `app/{runtime,bridge}.py`, `adapters/switchboard.py`, `tests/test_{trigger_actions,watch,bridge,switchboard}.py`, `docs/lane-merge-notices.md` |
| 4 | 94 | `core/{trains,conflicts,merge_gate,merge_controller,branch_updates,outside_merge}.py`, `ports/github_write.py`, `app/runtime.py`, `tests/test_{trains,controller_fixture_merge,merge_controller_e2e,merge_freeze}.py`, `docs/features.md` |
| 5 | 95 | `ports/work_items.py`, `adapters/work_items_{bmad,github_issues}.py`, `adapters/github/deployments.py`, `core/{evidence,reports,run_reports,routing,checklists}.py`, `tests/test_{evidence,work_items,deploy_status,checklist_lifecycle}.py`, `docs/features.md` |
| 5 | 96 | `core/{remote_jobs,actions,run_reports,outbox,budgets}.py`, `app/runtime.py`, `tests/test_{remote_jobs,trigger_predicates}.py`, `docs/running.md` |
| 6 | 97 | `core/{human_queue,asks,ask_checks,goal_projection,search_sources}.py`, `adapters/store_sqlite/{human_queue,asks,search}_sql.py`, `tests/test_{human_queue,ask_checks,epic7_e2e,search_sources}.py`, `docs/features.md` |
| Any | 98 | `app/{serve,cli,daemon_start}.py`, `tests/test_{serve_http,daemon_start}.py`, `docs/running.md` |

## Verification after merge

Each build adds tests and a short docs section. Default-off checks use the current small github.com behavior. Port guidance is a diagnostic fix with no new switch. No mandatory external service. Use a custom HTTPS GitHub double, temporary Git histories, a fake clock, simulated train and worker transports, release fixtures and a disconnected host double. These prove enabled behavior without a live GHES instance, queue or fleet.

After release, record each story's live small-setup comparison with the option absent before closing it. Keep private details out. For each epic, check Requirements and Done when, run the retrospective and record its verdict and follow-ups before closure.
