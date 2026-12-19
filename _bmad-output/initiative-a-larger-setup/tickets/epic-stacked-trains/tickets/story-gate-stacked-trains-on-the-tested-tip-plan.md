---
title: Gate stacked trains on the tested tip
type: feature
ticket: 94
created: '2026-12-19'
status: built
baseline_revision: '6ca9ca0e78200fb757cc66527fdd34ccccccb8d7'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick, adversarial]
review_loop_iteration: 0
context: [AGENTS.md, _bmad-output/initiative-a-larger-setup/tickets/epic-stacked-trains/tickets/story-gate-stacked-trains-on-the-tested-tip.md]
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

The single-PR command pins only the head. Give a clerk or orchestrator a verdict for one ordered train, its tested base and its exact candidate. Reject an unsafe pass and return displaced members to the queue.

## Boundaries & Constraints

- Default off. Reuse the project writer, projected GitHub evidence, fixed rules, keyed sends and conflict advice. Preserve host and scale checks.
- Only a queue fixture may simulate an atomic landing. No live writer, scheduled retries of CI, winner selection, release or deployment.
- Work in isolated new modules until story 92 lands. Merge main before integrating shared files or assigning the migration revision.

## I/O & Edge-Case Matrix

| Scenario | Input | Expected | Refusal |
|---|---|---|---|
| Submit | Ordered open PR heads on tip or predecessor | Persist limits, lineage and pins | Invalid or excessive submissions leave no rows |
| Result | Trusted identity and exact pins | Record once across restart | Reject substitutions and worker reports |
| Gate | All members pass on tested tip | Same two pins at evaluation and dispatch | Pending, changed, frozen or discarded cannot land |
| Failure | Failed ancestor and independent train | Discard descendants, requeue eligible members once, hold culprit once | Escalate uncertain attribution or routing |
| Landing | Exact candidate observed | Record merge, promote dependent only at its base | Refuse a last-moment tip or candidate change |

</frozen-after-approval>

## Code Map

- Under `src/plotroom`, `core/ledger.py` serializes inputs and confirms pinned gate reads. Reuse `core/merge_gate.py` load_gate_snapshot and evaluate_gate for each member, including freeze, marked fix and scale readiness.
- `core/merge_controller.py` emits MERGE_READY and classifies observations. Retire old offers and guard staged dispatch in `app/runtime.py`. Use `core/merge_lane.py` ownership, catalog routes and UnitOfWork.enqueue_action.
- `core/conflicts.py` uses one queue peer today. Extend its pin checks and SQLite pending links to cover independent candidates. Preserve landing evidence through projection churn and reuse ancestry and delivery receipts.
- `tests/test_conflicts.py`, `test_branch_updates.py` and `test_merge_controller_e2e.py` supply temporary ledgers, pinned evidence and GitHub doubles.

## Tasks & Acceptance

- [x] Add failing scenarios and a queue double in `tests/test_trains.py`. Implement bounded transitions and typed pins in `core/trains.py`.
- [x] Extend `ports/store.py`, `core/unit_of_work.py`, `adapters/store_sqlite/{ledger_sql,trains_sql}.py` and `migrations/versions/` for durable results, membership, transitions and keys. Test populated backup and upgrade in `tests/test_migrations.py`.
- [x] Integrate gate, observations, conflicts and suppression at the sites above. Register events and items in `core/catalog.py`. Wire opt-in settings in `app/{config,serve}.py` and role-checked tools in `adapters/mcp/server.py`.
- [x] Document usage and upgrade in `README.md`, `docs/features.md` and `docs/tools.md`. Update story status only. Review adversarially and verify.

Given a stack at either limit, when a submission exceeds it, then the existing queue and warnings survive restart unchanged.

Given a queue-only collision, when the train lands and observations replay, then each waiting lane receives one prompt and obsolete warnings disappear.

Given a changed tip, member, order, fixed rule or freeze, when the clerk exercises the fixture, then no write occurs. Only a marked fix may pass on red main.

Given a failed ancestor, when its result replays, then holds and queue transitions occur once, independent trains survive and late passes cannot revive descendants.

Given either controller setting, when tracking is active, then pending and stale members receive no independent command and no train write is queued. Given absent settings, when the small github.com fixture runs, then single-PR advice stays unchanged.

## Implementation Notes

Story 92 (branch `codex/claims-92`) lands first per the current build instructions, superseding the scheduling note about 93. Stop after isolated modules, fixtures and tests until the coordinator confirms the merge. The parent lane will merge main, handle Git operations, review and run the full suite. Use only temporary directories and fixtures. Never access user configuration or a running daemon.

The isolated queue binds immutable ordered heads, predecessor and base to a candidate SHA. A project-scoped result ID can only replay the same inputs. Failure transitions and holds use the same writer transaction. The gate evaluates every member, including the orchestrator-only marked fix, before comparing both pins in a synchronous fixture.

The focused tests exposed existing head-only offers before the controller refresh. Submission now withdraws them immediately. The fixture passes a stored train candidate through the existing comparison input and observes one prompt per waiting lane across restart. The new feed derives separate negative peers for independent candidates and includes every unlanded ancestor. Automatic publication, controller and transport integration still await story 92.

The isolated schema is installed only in temporary test databases. Move it to the numbered revision after merging main and remove the test installation and catalog shims. Verify upgrade from the then-current head.

After merging main at `614d52062e5998e67a943f080beb2725a13296eb`, revision `0035` extends `0034`. The populated upgrade test checks both files and proves existing PRs start outside trains. The final tests use the normal catalog, migration and project ledger.

Both limits together enable the four train tools. Candidate SHA identifies a submission and result ID identifies a report. A clerk or orchestrator attests the external evidence. Live confirmation uses the same budgeted reader as the single-PR gate outside the writer, then checks current local facts and the confirmations together. The three-line runtime guard retires older fixture actions before dispatch.

The full suite exposed tool discovery changes when tracking was off. Registration now depends on the project settings, preserving the existing disabled tool list. Reading that flag directly from configuration also preserves startup with unavailable projects.

## Plan Change Log

## Review Triage Log

Eight findings across the two reviews, including independent reports of two defects. Six high and two medium. All addressed in this change.

| Review | Verdict | Evidence and correction |
|---|---|---|
| Quick | High | Unfreeze recreated head-only commands because the command transaction lacked train membership. Both writer paths now apply the same train reconciliation before controller evaluation. |
| Quick | High | Separate live reads allowed a green unmarked member and a red marked member. Inconsistent main verdicts now refuse the train. |
| Quick | High | An advancing tip erased queue links before merge SHA enrichment. Keep links until a confirmed landing or explicit failure, and recognize a verified late landing without authorizing another write. |
| Quick | High | Reenabling tracking during a deferred refresh exposed old offers. Startup now withdraws every tracked offer. |
| Quick | Medium | Limit tests lacked persisted warnings. An integrated stack now checks queue and collision state after both limit refusals and restart. |
| Adversarial | High | A red main between confirmations let an unmarked member ride with a marked fix. A mixed-verdict fixture now proves zero writes. |
| Adversarial | High | A previously verified landing reported after the next default tip lost prompts and was classified outside the gate. The delayed fixture verifies both observations and one prompt per waiting lane across restart. |
| Adversarial | Medium | Ignored late results left an ID available for another candidate. A no-op receipt now binds it across restart without changing the discarded result. |

## Design Notes

Keep candidate comparison separate from execution. A child can be compared while waiting, but can only pass the gate once the projected default tip is its tested base and the parent landed.

## Verification

- `uv run python -m pytest tests/test_trains.py tests/test_conflicts.py tests/test_migrations.py` covers transitions, transports, prompts and upgrade.
- `uv run ruff check src tests`, `uv run ruff format --check src tests`, `uv run pyright`, `uv run python tests/depcheck.py` and `uv run python -m pytest -n 4 --dist worksteal` must pass.
- After release the verification lane records the version and compares small-setup advice and absence of train state and writes.

Python 3.14 passed 3,779 tests after review. The 101 focused checks covered the enterprise fixture with 150 PRs, both transports, staged action suppression, delayed merge observations, replay and populated upgrade. Ruff lint and formatting, Pyright, dependency checks and diff checks passed. No review findings deferred. The live comparison remains with the verification lane after release.
