---
title: Recover remote job results after disconnect
type: feature
ticket: 96
created: '2026-12-19'
status: built
baseline_revision: 'e3158d4808c0e952648531fc1526232598538edb'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

An orchestrator can lose the worker's first report or miss completion while disconnected.
A second launch can duplicate expensive work and a reused process ID can target a different job.
Keep one durable request, worker binding, job identity and result per detached job. Poll worker
reports through the project ledger. Only the worker starts or cancels anything.

## Boundaries & Constraints

- Default off. Require explicit orchestrator authorization, an allowed target and the bound
  worker. Keep project and lane scope across retries, restarts and configuration changes.
- No remote connection, execution adapter, credential fields, local path access or action
  derived from event text. Results confer no approval or evidence. Leave ordinary run and
  budget semantics intact. No live infrastructure changes or release.

## I/O & Edge-Case Matrix

| Input or state | Expected behavior | Failure handling |
|---|---|---|
| Lost start report | Recover identity and paths once | Reconcile before another start |
| Unreachable, missing or incomplete | Show observation and bounded retry | Never infer completion |
| Complete matching receipt | Collect result and exit status once | Preserve across replay |
| Unknown, stale or mismatched liveness | Refuse cancellation | Spend request without a delayed send |
| Live at request and dispatch | Worker checks again and acts once | Record outcome even if worker refuses |
| Wrong project, role, target or path | No effect | Refuse before storing untrusted data |

</frozen-after-approval>

## Code Map

Paths below start at `src/plotroom/` unless rooted in tests or docs.

- `core/catalog.py` and `core/ledger.py` own writer rules, receipt replay and checkout
  scope. Reuse `owns_worker_lane` and the opt-in registration pattern from pickup.
  Exceptions roll back receipts. Durable refusals must be command results.
- `core/unit_of_work.py`, `ports/store.py` and `adapters/store_sqlite/ledger_sql.py`
  expose optional transaction stores. `app/runtime.py` runs project ticks inside the writer.
- `app/config.py`, `app/serve.py` and `adapters/mcp/server.py` control per-project
  registration and transport exposure. Reuse authenticated project selection.
- `core/run_reports.py` and `core/budgets.py` remain independent of job authority.
  Ordinary retryable delivery cannot safely carry a cancellation.

## Tasks & Acceptance

- [x] Add `tests/test_remote_jobs.py` with a detached host double, fake clock, outage
  trace, duplicate dispatch and project isolation cases. Run against missing behavior.
- [x] Build `core/remote_jobs.py` and `adapters/store_sqlite/remote_jobs_sql.py` for
  validated targets, a keyed worker handoff, observation tracking and result polling.
- [x] After Story 95 lands, merge main. Add the next revision under
  `adapters/store_sqlite/migrations/versions/`, connect the transaction store and verify
  backup and upgrade of an existing ledger in `tests/test_migrations.py`.
- [x] Wire opt-in config, commands, guarded replay, status reads and runtime polling in
  the files above. Cover both MCP transports and the default-off setup in tests.
- [x] Update `README.md`, `docs/tools.md`, `docs/running.md` and Story 96 status.
  Document migration and worker responsibilities. Review adversarially and run CI checks.

**Acceptance criteria**

- Given a worker that loses its first report, when the orchestrator reconnects, then the
  same detached job is reconciled and the launch count stays one.
- Given completion during disconnect, when polling resumes through outages and incomplete
  reports, then one result and exit status survive subsequent restarts.
- Given unsafe identity or liveness, when cancellation is requested or replayed, then
  recovery delivers no cancellation until a fresh authorized request.
- Given a live job, when dispatch is duplicated or a host restarts mid-request, then
  the worker cancels at most once and only the matching instance.
- Given two projects on one host, when one reports or cancels the other's job, then
  neither collection nor cancellation crosses the boundary.
- Given no new settings, when run reports and budget stops are used, then existing behavior
  persists without any managed job, dispatch or polling.

## Implementation Notes

- Read AGENTS.md first. Public repo, American English, synthetic examples only, no attribution.
  Use temporary directories and fixtures only. Never access real configuration or a running
  daemon. No remote operations or commits during implementation.
- Story 95 has not landed. This pass covers only the first two tasks in **new** modules
  and tests. Leave the shared files, migration and full-suite work for the next pass
  after the coordinator signals the merge. Report the remaining tasks when isolated checks pass.
- The isolated tests first failed on the missing module. The new cases then caught missing
  inbox discovery, start reconciliation and job identity guards. All 25 now pass. The fixture
  uses a temporary schema until the migration lands in this branch.
- A start authorization is consumed once. A worker that received no response can report
  `not_started` only after retiring the key permanently without execution. Cancellation
  requires an observation less than 30 seconds old and another check after the request.
  Retry delays double from one second to a minute. Results are limited to 64 KiB.
- Integration must suppress dispatch on receipt replay, reject changed command arguments,
  enforce checkout scope on worker reads and writes, and use the authenticated project.
  Expose only the rendered job view. Use the same ledger for the runtime tick and tools.
- Merged main at `feb0c41890dc92cbbb761470218f557aec6ec2db`. Revision `0038` follows
  `0037`. The fixtures now migrate real SQLite files. HTTP and stdio exercise opt-in
  commands, role restrictions, replay suppression and collection across restarts.

## Plan Change Log

## Review Triage Log

The adversarial check reproduced one high-risk race. A delayed outage report could leave
a cancellation pending if a newer recovery arrived first. The regression now checks that
the newer observation survives while the original request is spent.

Quick review found two high and three medium issues. All five were patched, with none
deferred or dismissed.

| Finding | Verdict and verification |
|---|---|
| Delayed first identity | High. An earlier running report now binds the first instance without reviving liveness after a later outage. A replacement result is rejected. |
| Missing cancellation outcome | Medium. A completed job stays discoverable until the worker reconciles the dispatched cancellation. The inbox grants no further action. |
| Archival during execution | High. Both archive paths save through the writer. Outstanding dispatches now prevent archival and completed results remain readable after archival. |
| Stale request replay | Medium. A stored response previously returned paths after the root changed. Replay now checks the current binding and lane first. |
| Foreign dispatch check | Medium. A foreign job could invalidate the local check. The writer now rejects identity mismatches before changing the local observation or cancellation. |

Follow-up review found one high-risk case. A known process that died without producing a
result could prevent archival indefinitely. A worker can now attest `lost` for its exact
known instance. The regression checks that the job leaves the polling and archival queues,
pending cancellation is refused, and a delayed matching result remains collectible.

## Design Notes

Use a worker pull protocol. Only a one-time dispatch response can authorize action.
A worker retains the action key and checks the immutable process incarnation again immediately
before signaling. A report can revoke a pending cancellation. Keep result intake durable
so a tick can collect it even after restart.

## Verification

- `uv run python -m pytest tests/test_remote_jobs.py tests/test_migrations.py` exercises
  recovery, refusal and upgrades.
- `uv run ruff check`, `uv run ruff format --check`, `uv run pyright`,
  `uv run python tests/depcheck.py` and `uv run python -m pytest -n 4` must pass.
- Final local run on Python 3.14 passed all 3,905 tests, including both MCP transports.
  Ruff, Pyright, the dependency check and the staged diff check passed.
- After release, the verification lane records the version and compares run reporting
  and budget stops on a small github.com setup with no remote job settings.
