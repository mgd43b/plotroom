---
title: "Page decision and ask histories and rotate pending checks"
type: feature
ticket: 113
created: '2026-12-19'
status: built
baseline_revision: '292d2fba2d1e2852553907b4e928d1a6f5f6c2c5'
route: full
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

Mixed histories currently append references to copies, and every tick rereads all pending asks. Give operators stable bounded pages and make pending reconciliation advance through the backlog even across restarts.

## Boundaries & Constraints

Keep every opt-in off by default and preserve small replies, disabled reference writes, exact filters, project isolation, private search, citation validation and settlement authority. Never fetch a locator. Work only in this worktree, use temporary fixtures and no live daemon, config or provider. Keep edits to shared ledger files minimal. No push or commit during implementation.

## I/O & Edge-Case Matrix

| Scenario | Input | Expected behavior | Error handling |
|---|---|---|---|
| Interleaved history | Ties and multiple pages | Ascending creation time then local ID, each match once | Reject malformed page arguments |
| Exact governs | Matching and near-miss tickets | Only matching full decisions | No reference fallback |
| Stale filter | Settled, open and snoozed items | Only active stale asks | Preserve existing semantics |
| Pending backlog | Tail due, prefix still pending | Bounded rounds resume across restart, each due item once | Cursor rolls back with transaction |
| Shared external entry | Copy and reference | Only copies establish proof | Workers refused even on continuation |

</frozen-after-approval>

## Code Map

- `src/plotroom/core/ledger.py` lists currently concatenate both sources. Keep the existing list-returning calls for small histories and authorize before paging. `core/decision_log.py` owns reference metadata. Preserve observer mapping and unverified records even after opt-out.
- `src/plotroom/adapters/mcp/server.py` exposes decisions and asks. Return a continuation only on nonfinal pages. Keep existing reply keys and filters. Use a bounded default and maximum, e.g. 50, and a validated exclusive continuation for the last returned pair. Keep tokens usable through timestamp ties.
- Under `src/plotroom/adapters/store_sqlite/`, `human_queue_sql.py`, `asks_sql.py`, `decision_log_sql.py` read unbounded histories. Use indexed seeks and limits after filtering, with at most one lookahead per source. Merge bounded rows. `store.py`, `src/plotroom/ports/store.py` and `tests/fakes.py` must agree.
- `core/unit_of_work.py::refresh_asks` and `core/asks.py` consume pending references and copies. Keep state-backed reminder identity and immediate reference checks. Reuse `project_meta` in the same SQLite writer transaction for independent progress per repository and reference stream. Avoid updates for short histories. Preserve complete issue coverage in the separate GitHub projection reader.

## Tasks & Acceptance

- [x] Add regression tests first in `tests/test_decision_log*.py`. Use the existing opened, clock and transport fixtures. Demonstrate the old unbounded behavior. At two sizes above the bounds record fixture and serialized page sizes and actual pending rows per pass in CI, with deterministic assertions. Include ties, both filters, settled asks, restart, worker refusals, same-entry authority and project isolation.
- [x] Implement bounded reads across the listed SQL modules, store port, ledger and MCP tools. Add the minimum index-only migration after the current local head in `src/plotroom/adapters/store_sqlite/migrations/versions/` for chronological seeks and pending copy checks. Check upgrade from populated previous storage. The lane will confirm the final parent after integration.
- [x] Bound both pending queries with durable independent cursors. Cap each round at its initial highest ID to guarantee wrap even during new inserts. Preserve immediate small-set behavior. Verify exact multiples and replay.
- [x] Document page size, continuation, ordering, pass limits, migration and reminder latency in `docs/tools.md`.

Given large mixed histories, when paging filtered or unfiltered, then each matching record appears once with bounded reads. Given earlier pending records, when passes repeat across restart, then due tail records get one reminder apiece within bounded work. Given a worker or a reference, when attempting privileged access or proof, then existing refusals still hold and a full copy retains its original authority.

## Implementation Notes

The old lists returned 200 and 406 rows, and the old passes loaded 100 and 203 rows per stream. The new pages and passes cap each at 50. Peak fixture replies were 14,689 bytes for decisions and 21,898 for asks. The populated upgrade adds four indexes. EXPLAIN on 1,200 rows per source confirmed indexed reads after explicitly selecting the pending reference index. All 158 focused tests passed along with Ruff, Pyright and dependency checks.

## Plan Change Log

## Review Triage Log

Three medium findings patched, none deferred.

- CI captured the measurements without displaying them. The tests now append the four numeric records to the step summary.
- Settlement of the final pending records left an empty pass. The reader now starts another bounded round immediately when the saved tail is empty.
- Separate connections could split a settlement across copies and references. Both reads now share a transaction. The concurrent settlement test observes both records pending and then both settled.

## Verification

- `uv run --frozen python -m pytest -q tests/test_decision_log*.py tests/test_human_queue.py tests/test_ask_checks.py tests/test_migrations.py` should pass, including compatibility, replay and migration.
- Run Ruff check and format check, Pyright and `uv run --frozen python tests/depcheck.py`. No new dependencies.

## Code Review

### 2026-12-19

- [x] Preserved the complete lists, decision insertion order and immediate copy checks for a project without a decision log or explicit page arguments. A 51-copy fixture failed before this change. The MCP handlers expose continuations, while the internal list-only helpers now refuse a partial result.
- [x] Bounded sparse ticket and stale filters. An indexed key lookup caps each scan at 50 candidates. A page with no matches can advance to the next range. Added missing-ticket and no-stale cases, a continuation query plan check and progress assertions.
- [x] Verified the entire second round, including new arrivals, eight persisted reminders and stable original IDs. Interleaved the second repository read before clearing progress.
- [x] Verified stale-only continuations over HTTP and stdio with fresh and settled asks interleaved.

All three record writers use fixed-precision UTC creation timestamps. The active reminder key is derived from its kind and subject even when snoozed. The work bound covers pending ask rows. GitHub issue synchronization and the amount of comment evidence for one selected issue retain their existing behavior.
