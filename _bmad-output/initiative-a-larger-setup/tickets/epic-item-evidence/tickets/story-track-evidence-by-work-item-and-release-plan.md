---
title: Track evidence by work item and release
type: feature
ticket: 95
created: '2026-12-19'
status: built
baseline_revision: '0d3c78014a8e9f864c9a4af3f4d48a9d49ba6e91'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick, adversarial]
review_loop_iteration: 0
context: [AGENTS.md, _bmad-output/initiative-a-larger-setup/tickets/epic-item-evidence/tickets/story-track-evidence-by-work-item-and-release.md]
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

A PR checklist cannot show whether a work item has all its proof across environments. Track versioned requirements from the read-only source, accept independent owner receipts and route requests and gaps on the project board.

## Boundaries & Constraints

- Use the single writer, authenticated project, typed commands, bounded reads and existing board. Preserve the default small github.com setup, the trusted host and polling budget.
- Never infer release order from text or SHA. Never deploy, approve, close issues, edit tickets, archive lanes or satisfy checklist steps. No live verification or release in this lane.
- Prepare new files in isolation until story 93 merges. Merge main before integrating shared files, assigning the migration revision and running the suite.

## I/O & Edge-Case Matrix

| Scenario | Input | Result | Refusal |
|---|---|---|---|
| Read | Versioned requirements including local and two environments | Start in needs evidence, retain outside ready list | Reject ambiguous definitions and version rollback |
| Collect | Owner and release bound to a current check | Keep provenance, pass only when all pass | Reject foreign, stale or unknown proof |
| Reopen | Later failure with reason and reference | One gap to assigned lane until correction | Replay cannot clear it |
| Release | Authorized comparable success | Request newly eligible outstanding checks once | Ignore failed, older, unrelated and duplicate facts, escalate missing routes |
| Supersede | Changed version or route | Retire obsolete requests | No inherited pass across versions |

</frozen-after-approval>

## Code Map

- Under `src/plotroom`, use `ports/work_items.py` WorkItemSource.body like the brief reader in `adapters/mcp/server.py`. Read outside the writer. Share the local, enterprise tree and projected issue adapters.
- `core/catalog.py` and `core/ledger.py` supply command receipts and worker scope via owns_lane. Use `core/routing.py` action-to-lane mappings and current assignments for gaps. Keep run reports and deployment observations independent.
- `core/unit_of_work.py` raises durable state-backed items. Clear before switching recipients because an update retains the old role. Follow the train store port pattern for SQLite.
- `tests/test_epic3_e2e.py` supplies both transports. Reuse temporary ledger and migration fixtures.

## Tasks & Acceptance

- [x] Write failing cases in `tests/test_evidence.py` and build `core/evidence.py` for typed requirements, version checks, ordered releases, owner proof and board transitions.
- [x] Add `adapters/store_sqlite/evidence_sql.py` and a chained migration for requirements, receipts, release observations and request keys. Wire `ports/store.py`, `core/unit_of_work.py` and `adapters/store_sqlite/ledger_sql.py`. Exercise populated backup and upgrade in `tests/test_migrations.py`.
- [x] Register opt-in settings and tools in `app/{config,serve}.py`, `core/{catalog,ledger}.py` and `adapters/mcp/server.py`. Reconcile owner changes and restart. Test HTTP and stdio.
- [x] Update `README.md`, `docs/{features,tools}.md`, migration guidance and story status. Review adversarially.

Given mixed requirements, when releases and receipts replay after restart, then only the correct owners see outstanding work, and the orchestrator can inspect each item's current proof.

Given a passed item, when the ticket and lane are read, then the source, checklist, deployment and approval are untouched.

Given no new settings, when the usual checklist, route and run report are exercised, then their behavior is unchanged and no evidence requests appear.

## Implementation Notes

Work in two stages. Until the coordinator confirms story 93 has landed, implement only new isolated modules, fixtures and tests, run focused tests and return for integration. Leave all existing files, migration numbering and full-suite runs for the second stage. Use temporary directories and fixtures, never personal config or running daemons. No remote writes.

- The initial fixture failed to import the missing adapter. The isolated implementation now has 17 passing tests. The temporary schema in `tests/test_evidence.py` will give way to the migration and transaction port during integration.
- The explicit release order determines eligibility. A deployed receipt also needs a successful observation of its exact release by the configured source lane. Local checks use a null minimum and no release.
- A failing reassignment test exposed that a finished lane and its replacement may both name one issue. Gap routing now accounts for checklist completion, held claims and unpushed work. Removed workers cannot receive new requests or record receipts.
- Baseline checks covered 31 existing checklist, route, run and transport cases. The default-off fixture preserves the ordinary checklist, route, run event and empty board. Integration still needs both transports, migration and full-suite verification.

- Integrated after merging main with story 93. Migration `0037` follows `0036`. Replaced the temporary schema and private transaction access with the migrated store and public port.
- The first full run found eight failures because disabled projects received a new catalog keyword. Registering evidence only on enabled projects preserved the existing builder contract. The corrected suite passed all 3,860 cases, including the transport, upgrade and default-off checks.
- A pass stays bound to its routed lane. Reassignment retains provenance and requests new proof. Disabled projects retire old board items and register no evidence kinds.

- Final verification after review patches passed all 3,863 tests on Python 3.14, including 70 evidence, transport and migration cases. Ruff, formatting, Pyright for 3.14 and 3.15, dependency boundaries and whitespace checks passed. Live comparison remains for the verification lane after release.

## Plan Change Log

## Review Triage Log

Seven findings across two reviews. Four high and three medium. All patched, none deferred.

| Review | Verdict | Evidence and patch |
|---|---|---|
| Quick | High | A request first unlocked at v9 could be reassigned after a v10 pass with a release the writer rejected. Apply the previous receipt floor to rerouting. |
| Quick | High | Removing v10 allowed a v9 correction after a v10 failure. Refuse incomparable replacements. |
| Quick | Medium | The gap path cleared the missing route even though no lane could correct the check. Preserve the gap and independently flag the missing owner. |
| Quick | Medium | Lane activity read all open items and reloaded holders per gap. Page outstanding references and share assignment lookups across the refresh. |
| Adversarial | High | The reroute test reproduced the stale v9 request. It now accepts the replacement owner's proof at v10. |
| Adversarial | High | The restart test reproduced a lost failure with incomplete ordering. The failed receipt now survives. |
| Adversarial | Medium | An archived owner suppressed escalation. A 66-item fixture now verifies both the assigned gap and the missing route through reassignment. |

### Pull request review

- Medium, patched. The outstanding-item query could scan board history. Replaced it with indexed lookups for active gaps, routes by lane and current requirements by route. A query plan test verifies the partial index.
- Medium, patched. Lane updates refreshed unrelated checks. Collect affected owners, assignments, claim and checklist changes in the writer. A traced test observed two unrelated reads before the patch and none after it. The 72 focused tests passed.

## Design Notes

Use a dedicated JSON block with an explicit work-item reference and increasing version. Use an operator-supplied list for release order and a configured source per environment. A check names a route, kind, environment and minimum release. A local check explicitly needs no release. A sequence per check orders corrections independently of delivery time.

## Verification

- `uv run python -m pytest tests/test_evidence.py tests/test_migrations.py`
- `uv run ruff check`, `uv run ruff format --check`, `uv run pyright`
- `uv run python -m pytest -n 4` and `git diff --check`
