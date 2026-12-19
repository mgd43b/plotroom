# Write-list for a larger setup, 2026-12-19

**DRAFT — no tracker changes.** The coordinator shows this list to Matt before any GitHub Issues work. The ticketing go-ahead covers this docs PR only. Recommendations below are open choices.

Source — the request for a larger setup, checked against main at `9729fd0`, [the initiative constraints](../../initiative-orchestration-control-plane/initiative-orchestration-control-plane.md#constraints) and [the architecture spine](../../initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md).

## Placement and proposed creates

Propose one new milestone, [A larger setup](../initiative-a-larger-setup.md), seven epics and ten stories, nine under epics and one standalone. No assignees, edits to existing issues, comments or closures. No changes to drafts 81–82 or entries 87–88. IDs here are tree IDs, independent of GitHub numbers.

The active initiative's eleven epics target the existing control plane. A larger setup introduces a measurable scale target and asks who may release work, merge or execute a job. A separate initiative keeps those decisions out of the approved baseline. The existing platform is the starting point. GHES and refresh share one GitHub reader. Claims and pickup share item and heartbeat identity. The other five outcomes have independent acceptance checks. A busy port affects any setup.

Create parents before children if approved. Use story or epic type and the indicated risk. Stories enter backlog. Apply `hitl` to the six stories with choices below. Each feature story links to its parent and each `after` target becomes a blocking relation. The port story has no parent or milestone. The milestone has no prerequisite. Its risk is high and migration is required for the durable features.

| Entry | Type and title | Risk | after | Change from today | Ledger migration | Matt's call |
|---|---|---|---|---|---|---|
| 100 | Epic · [GitHub reads for a larger setup](epic-github-at-scale/epic-github-at-scale.md) | High | — | Projects can use a trusted GitHub Enterprise Server (GHES) origin and refresh more than 100 PRs without weakening the merge gate. | No | 89 |
| 101 | Epic · [Textual conflicts before landing](epic-textual-conflicts/epic-textual-conflicts.md) | High | 100 | A queue builder and the affected lanes see likely textual conflicts before choosing a candidate. | Yes | — |
| 102 | Epic · [Lane activity and pickup](epic-lane-activity/epic-lane-activity.md) | High | 100 | An orchestrator can distinguish active claims, missed messages and stopped workers across several machines. | Yes | 92, 93 |
| 103 | Epic · [Stacked trains at the merge gate](epic-stacked-trains/epic-stacked-trains.md) | High | 100, 101 | The clerk can tell which tested train is still safe to land and which candidates need another run. | Yes | 94 |
| 104 | Epic · [Evidence for each work item](epic-item-evidence/epic-item-evidence.md) | High | 100 | Owners learn which evidence a release unlocks and lanes see failed checks return as gaps. | Yes | — |
| 105 | Epic · [Durable remote jobs](epic-remote-jobs/epic-remote-jobs.md) | High | 100 | An orchestrator can recover a job after losing its connection without risking a duplicate launch or blind cancellation. | Yes | 96 |
| 106 | Epic · [External decision log references](epic-decision-log/epic-decision-log.md) | High | 100 | An orchestrator can find an authoritative external entry without mistaking its location for verified words. | Yes | 97 |

## Stories in build order

| Entry | Type and title | Risk | after | Change from today | Ledger migration | Matt's call |
|---|---|---|---|---|---|---|
| 100.89 | Story · [Connect one project to GitHub Enterprise Server](epic-github-at-scale/tickets/story-connect-one-project-to-github-enterprise-server.md) | high | — | Only api.github.com and loopback PAT fixtures pass validation. Add trusted REST, GraphQL and web URLs with host-bound credentials and capability checks. | No | 89 |
| 100.90 | Story · [Refresh 150 open PRs within budget](epic-github-at-scale/tickets/story-refresh-150-open-prs-within-budget.md) | high | 100.89 | The gate refuses above 17 even though reads rotate. Reuse host-scoped observations across refreshes and judge each PR on current evidence. | No | — |
| 101.91 | Story · [Predict textual conflicts and prompt the waiting lane](epic-textual-conflicts/tickets/story-predict-textual-conflicts-and-prompt-the-waiting-lane.md) | high | 100.89, 100.90 | Path overlaps cannot predict a textual merge. Compare pinned PRs, the tip and queued candidates, then notify the waiting lane on landing. | Yes | — |
| 102.92 | Story · [Keep claims while work continues](epic-lane-activity/tickets/story-keep-claims-while-work-continues.md) | high | 100.89, 100.90 | Path claims and lane assignments have separate lifetimes. Link them to evidence and expose only genuinely free work. | Yes | 92 |
| 102.93 | Story · [Track urgent pickup and stopped workers](epic-lane-activity/tickets/story-track-urgent-pickup-and-stopped-workers.md) | high | 100.89, 100.90, 102.92 | Transport receipts and wait counts cannot prove pickup or worker health. Track deadlines, lane receipts and stop episodes. | Yes | 93 |
| 103.94 | Story · [Gate stacked trains on the tested tip](epic-stacked-trains/tickets/story-gate-stacked-trains-on-the-tested-tip.md) | high | 100.89, 100.90, 101.91 | Single-PR verdicts and fixture writes have no train lineage. Track ordered candidates, reject stale passes and unwind failures. | Yes | 94 |
| 104.95 | Story · [Track evidence by work item and release](epic-item-evidence/tickets/story-track-evidence-by-work-item-and-release.md) | high | 100.89, 100.90 | Checklist steps belong to a PR head. Add independent requirements, owner receipts, gaps and release-based routing per work item. | Yes | — |
| 105.96 | Story · [Recover remote job results after disconnect](epic-remote-jobs/tickets/story-recover-remote-job-results-after-disconnect.md) | high | 100.89, 100.90 | Run reports describe state and budget stops send messages. Add durable job identity, detached launch, polling and guarded cancellation. | Yes | 96 |
| 106.97 | Story · [Reference an external decision log from decide and ask](epic-decision-log/tickets/story-reference-an-external-decision-log-from-decide-and-ask.md) | high | 100.89, 100.90 | Both tools require local text and validate GitHub citations. Add project-scoped entry locators and distinguish them from verified words. | Yes | 97 |
| Backlog 98 | Story · [fix: Explain how to change a busy listen port](../../backlog/story-fix-explain-how-to-change-a-busy-listen-port.md) | low | — | The top-level port setting already works but is buried. Surface it during setup and on address-in-use errors. | No | — |

## Choices for Matt

The affected stories carry `hitl: true` and an unresolved question in the breakdown. Record the chosen option, update the affected constraints or architecture if necessary and clear the question before building. Deferring GHES also blocks the dependent features unless Matt revises the order.

- **89 · C2, C13, AD-12 and the deliberate host guard.** The current allowlist prevents sending bearer tokens and signed App requests to an arbitrary host. GHES changes that trust boundary. Allow only an explicitly trusted HTTPS origin for all three bases (recommended), or retain the guard and defer GHES. Never accept an arbitrary API URL.
- **92 · C1, C4, C7, AD-2, AD-8 and Claims and overlaps R4.** Expiry would move a release from the lane or orchestrator to the system, and AD-2 forbids parsing message bodies. Propose release for explicit owner or orchestrator action (recommended), or authorize automatic expiry under a fixed opt-in policy and amend the writer rules. Use structured item mentions (recommended), or amend AD-2 to allow matching message bodies.
- **93 · C1, C4, C7, AD-8, AD-10 and AD-15.** A retry sends a message. Reassignment changes ownership, which requires orchestrator authority today. Allow keyed retries and propose a transfer to the orchestrator (recommended), or authorize automatic transfer to a configured backup under amended ownership rules.
- **94 · C1, C3, C4, R10, R22, AD-8, AD-11 and AD-16.** The fixed gate advises on live repositories. A train pass cannot enable a live writer or bypass the gate. Keep verdicts for clerk or orchestrator execution with simulated landing (recommended), or authorize a live atomic writer behind the separate per-project controller_merges switch. Keep it off by default.
- **96 · C1–C4, C7, C11, AD-8, AD-12, AD-14, AD-15 and AD-17.** Launching or canceling a process exceeds the automatic action list in C4. C3 still forbids deployment and infrastructure operations. Have a worker own execution and report results (recommended), authorize an explicit restricted job adapter with a new action boundary, or defer. No option permits deployment, infrastructure changes or trigger-driven spending.
- **97 · C6, R18, R19, R28, AD-6, AD-8 and the Human words convention.** A locator alone cannot satisfy the verbatim decision rule or prove GitHub comment history. Approve a distinct reference-only record for both tools with no implied approval (recommended), or keep verified copies and add supplemental links only.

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
| 5 | 96 | `core/{remote_jobs,actions,run_reports,outbox,budgets}.py`, `app/runtime.py`, `tests/test_{remote_jobs,trigger_predicates}.py`, `docs/running.md`. Direct execution would also need `ports/remote_jobs.py` and `adapters/remote_jobs.py` |
| 6 | 97 | `core/{human_queue,asks,ask_checks,goal_projection,search_sources}.py`, `adapters/store_sqlite/{human_queue,asks,search}_sql.py`, `tests/test_{human_queue,ask_checks,epic7_e2e,search_sources}.py`, `docs/features.md` |
| Any | 98 | `app/{serve,cli,daemon_start}.py`, `tests/test_{serve_http,daemon_start}.py`, `docs/running.md` |

## Verification after merge

Each build adds tests and a short docs section. Default-off checks use the current small github.com behavior. Port guidance is a diagnostic fix with no new switch. No mandatory external service. Use a custom HTTPS GitHub double, temporary Git histories, a fake clock, simulated train and worker transports, release fixtures and a disconnected host double. These prove enabled behavior without a live GHES instance, queue or fleet.

After release, record each story's live small-setup comparison with the option absent before closing it. Keep private details out. For each epic, check Requirements and Done when, run the retrospective and record its verdict and follow-ups before closure.
