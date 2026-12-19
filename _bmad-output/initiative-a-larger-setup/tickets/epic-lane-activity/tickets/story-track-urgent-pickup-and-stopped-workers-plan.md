---
title: Track urgent pickup and stopped workers
type: feature
ticket: 93
created: '2026-12-19'
status: in-progress
baseline_revision: '614d52062e5998e67a943f080beb2725a13296eb'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: []
review_loop_iteration: 0
context: [AGENTS.md, _bmad-output/initiative-a-larger-setup/tickets/epic-lane-activity/tickets/story-track-urgent-pickup-and-stopped-workers.md, _bmad-output/initiative-a-larger-setup/tickets/epic-lane-activity/epic-lane-activity.md, _bmad-output/initiative-a-larger-setup/initiative-a-larger-setup.md, _bmad-output/initiative-a-larger-setup/tickets/write-list-2026-12-19-a-larger-setup.md]
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

A delivery receipt cannot prove that a lane picked up work, and an active watcher cannot rule out a crash. Track urgent sends through explicit worker pickup, report missed deadlines and stopped workers to the orchestrator and bound automatic retries.

## Boundaries & Constraints

Use authenticated roles, structured evidence, the project writer, existing transports and a single ledger migration. Default off. Retry delivery under one stable key. Reassignment is only a proposal. Never release claims, move ownership, restart jobs, parse prose, change Switchboard or add a trigger action.

## I/O & Edge-Case Matrix

| Situation | Input | Outcome | Refusal or recovery |
|---|---|---|---|
| Urgent send | Explicit message and lane pickup before deadline | Record once across restart | Reject wrong worker, missing or ambiguous shared binding and sibling lane |
| No timely receipt | Tick or pickup at deadline or later | One miss even before delivery | Update original item on late pickup and stop retries |
| Current owner | Overdue across restart | Bounded retries with same key | Ambiguous route stays actionable, transferred work stays with new owner |
| Monitored lane | Heartbeat gap, crash or safety report | One stop per episode despite watcher | Recovery allows a later episode |
| Default setup | Ordinary send and board ack | Existing delivery and watcher behavior | No new deadlines |

</frozen-after-approval>

## Code Map

Paths under src/plotroom unless stated otherwise.

- core/ledger.py authorizes recorded targets before replay. Use catalog WriterRule, lanes.owns_lane and explicit worker, lane and message checks. A declared shared worker can lack session scope even with one lane. Checkout only narrows authority. Never guess a destination for a shared worker.
- core/claim_activity.py projects ItemActivity.heartbeat_at on accepted lane_update with item. Use that evidence independently of claim policy. Reuse claim_release.held_assignments and lanes._held_items eligibility including aliases, finished checklists and vetoes.
- core/unit_of_work.py enqueues a cause-derived send after a command receipt. Use next_items.ItemKind, save_item and clear_item. Preserve handled state and the original item ID on late pickup.
- app/runtime.py, core/bridge.py and core/outbox.py dispatch or lease after commit. adapters/switchboard.py and app/bridge.py carry the key. SQLite actions and outbox ignore duplicate inserts. Recheck before dispatch and lease, count attempts durably, avoid reopening active leases and suppress stale queued work.

## Tasks & Acceptance

- [x] First pass only until the coordinator hands off story 94. Start with failing fake-clock tests in tests/test_pickup*.py. Build isolated new core/pickup*.py modules and fixtures for the matrix. Exercise real domain code and both channel doubles as far as possible. Stop at the handoff gate, reporting remaining integration. Leave all existing files, shared paths and migrations untouched. No commits, remote operations, daemon, user config or private details. Use temporary directories.
- [ ] After the coordinator confirms 94 and the parent merges main, add SQLite persistence in adapters/store_sqlite/pickup_sql.py, ports/store.py and store wiring. Chain the migration from current head. Test backup and upgrade in tests/test_migrations.py.
- [ ] Wire opt-in project policy, typed orchestrator urgent send, worker pickup and structured stop reports in app/{config,serve}.py, core/{catalog,ledger,unit_of_work,lanes}.py and adapters/mcp/server.py. Exercise both MCP transports.
- [ ] Connect ticks and existing send paths, including pending and expired leases. Add replay, transfer and unrelated release checks. Update README.md, docs/{tools,lane-merge-notices}.md with settings and migration, and story status fields only.

### Acceptance

1. Given either channel, when the addressed worker acknowledges in time, then no miss occurs. Transport and board receipts alone never qualify.
2. Given a deadline, when a tick or late pickup arrives first, then exactly one miss survives restart and replay.
3. Given overdue work, when retries exhaust or ownership changes, then only delivery was retried and the orchestrator retains the decision.
4. Given monitoring, when a stop occurs, clears and recurs, then each episode alerts once.
5. Given a small github.com project, when settings are absent, then ordinary sends, ack and watchers remain unchanged.

## Implementation Notes

The isolated pass uses a policy window for urgent sends and one delivery key per command receipt. Automatic reservations check the original repository, channel, destination, relay board, worker and item holds. A shared worker route cannot direct delivery to one session. The authenticated worker must supply the message and lane and pass the existing scope checks. A missing binding for a declared shared worker fails even if only one lane is open.

An explicit crash or safety stop requires an explicit recovery. A heartbeat can end a gap. More serious evidence wakes a snoozed occurrence in place. A safety stop blocks retries even if the alert is snoozed.

The test harness temporarily registers the commands and carries pickup rows between ledger opens. The separate pickup_sql fixture uses temporary tables to verify persistence. Replace that fixture schema with the actual migration and move the command and queue wiring into the same writer transaction after handoff. Check the attempt limit at each lease, including expiry, and guard pending work when settings change. Test both MCP transports and review the complete diff before pushing.

## Plan Change Log

## Review Triage Log

## Verification

First pass on Python 3.14.10 passed 24 focused tests, Ruff lint and formatting, Pyright on the five new Python files and the core dependency check. Regression tests first reproduced a changed route receiving a retry, a retry after a safety stop, and a snoozed gap hiding a more serious stop. Integration, backup and upgrade, full suite and PR checks remain pending.

- First pass only, run targeted tests via uv run --frozen python -m pytest -q tests/test_pickup*.py and Ruff and Pyright on new files.
- After integration run uv run --frozen python -m pytest -n 4 -q, Ruff lint and format checks, Pyright, core dependency and diff checks. Adversarial review before PR. Live comparison belongs to the verification lane after release.
