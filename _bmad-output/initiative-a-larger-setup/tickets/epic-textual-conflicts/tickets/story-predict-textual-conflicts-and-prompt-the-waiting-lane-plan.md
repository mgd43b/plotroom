---
title: Predict textual conflicts and prompt the waiting lane
type: feature
ticket: 91
created: '2026-12-19'
status: built
baseline_revision: 'caa95ef823f7fef47daf0866c4f9ecd722e61a1c'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick, adversarial]
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

Two PRs can edit one file cleanly or collide on one line. Give the queue builder and lanes advance textual evidence. After a collision lands, prompt each waiting PR once to merge the updated default branch.

## Boundaries & Constraints

- Default off. Keep one GitHub projection, the single writer, role checks, bounded views, replay receipts, claims, existing notices and the fixed gate rules.
- Read only pinned objects from a trusted local mirror through a port. Run Git in scratch space without checkout, hooks, custom drivers, branch writes or network access.
- Advice only. Leave train ownership to story 94. No release or live checks here.

## I/O & Edge-Case Matrix

| Scenario | Input | Result | Failure handling |
|---|---|---|---|
| Default and pairs | Open heads and default tip | Clean or conflict for each comparison | Missing, unfinished or timed out is unknown |
| Queue | Ordered PRs and candidate SHA | Name candidate and members | Discard obsolete or late results |
| Refresh | 150 PRs, repeated and moved pins | Reuse exact results and bound each pass | Resume outstanding work outside writer |
| Assignment | Earlier or later PR | Warn at assignment or through next | Preserve gate verdict |
| Landing | Two waiters, delayed SHA, restart | One prompt each for updated default | No duplicates after ack, no prompt for a close |

</frozen-after-approval>

## Code Map

- `src/plotroom/core/github.py` and `github_projection.py` supply projected pull states, merge SHAs and MAIN. Reuse `merge_lane.owning_lane` for the recipient.
- `core/ledger.py` and `core/unit_of_work.py` serialize item changes and projection writes. `core/catalog.py` registers item kinds. `core/lanes.py` returns replayable assignment data.
- `adapters/mcp/server.py` renders the gate. Keep `core/merge_gate.py` verdict logic and rule 4 intact.
- `app/serve.py` wires supervised project inputs and `app/config.py` parses GitHub settings. SQLite uses SQLAlchemy Core and Alembic with pre-upgrade backups.

## Tasks & Acceptance

- [x] Write failing tests for the matrix, real Git histories, isolation, unchanged defaults and populated upgrades in `tests/test_conflicts.py` and `tests/test_migrations.py`.
- [x] Add a typed port in `ports/conflicts.py` and isolated merge and ancestry checks in `adapters/git_conflicts.py`.
- [x] Extend `ports/store.py` and `adapters/store_sqlite/{store,ledger_sql,conflicts_sql}.py` with durable comparisons, pending collisions and landing deduplication. Add one revision under `migrations/versions/`.
- [x] Implement bounded comparison scheduling, current-input checks and ordered candidate input in `core/conflicts.py`. Connect the ledger, item kinds, lane response, gate details and supervised opt-in runtime above.
- [x] Document configuration, limits and migration in `docs/features.md`, `docs/tools.md` and `README.md`. Update only the story status fields.

Given a small github.com fixture, when the option is absent, then path items and gate output stay unchanged with no comparison work or prompt.

Given a queued-only conflict, when the tip or candidate changes during a comparison, then the earlier answer cannot replace current advice.

Given two open waiting lanes, when merge evidence finally confirms a landing on the default branch, then replay across restart and acknowledgment produces one actionable item per waiting PR.

## Implementation Notes

Verification used only temporary repositories, fixture services and isolated ledgers. The change leaves the existing GitHub projection and path checks intact.

A supervised project task reads a consistent snapshot. Each pass checks up to 32 comparisons and eight pending links, with at most four concurrent Git commands. A second pin check protects publication through the project writer. Merge advice is added to the gate response after evaluation. Story 94 can supply an ordered candidate and withdraw it.

The five acceptance fixtures and populated-ledger upgrade failed on the baseline. With the feature enabled, a 150-PR double completed 11,325 unique comparisons in 354 passes with four in flight at peak. The next refresh called the double zero times. The Git isolation fixture uses real temporary histories.

## Plan Change Log

## Review Triage Log

The quick and adversarial reviews found four high and one medium issue. All five were patched and tested. No findings were deferred.

| Review | Verdict | Evidence and correction |
|---|---|---|
| Quick | High | A waiting head move during delayed enrichment erased its merged blocker. Retain the pending link for an open waiter after the blocker merges. |
| Quick | High | Only PR pairs had pending links. Preserve evidence of an exact candidate landing and use the waiting PR and landing SHA for deduplication. |
| Quick | High | A rewritten default tip could leave an obsolete prompt visible. Suspend the item and recheck ancestry against the new tip. |
| Quick | Medium | Ten preview rows could mask later collisions. Surface affected PRs and totals with a path to gate detail. |
| Adversarial | High | Git returned a clean fast-forward with a missing head blob in a temporary repository. Verify the pinned object trees before accepting a clean result. |

The GitHub confirmation reader checks PR number through its request and validates the observed head SHA, branch, repository, state and timestamp before returning a fresh bundle. The ledger also checks for changes during confirmation.

## Design Notes

A projected merge can precede its SHA or the mirror update. Keep pending links independent of the open list and verify ancestry against the pinned default tip. Record delivery with the item in one transaction.

## Verification

- `uv run python -m pytest tests/test_conflicts.py tests/test_migrations.py` for the matrix and upgrade.
- `uv run ruff check src tests`, `uv run ruff format --check src tests`, `uv run pyright`, `uv run python tests/depcheck.py` and `uv run python -m pytest -n 4 --dist worksteal` must pass.
- After release the verification lane records the version and compares the live small setup with the option absent.

Python 3.14 passed 3,683 tests after review, including the 48 focused checks. Ruff lint and formatting, Pyright, dependency checks and diff checks passed. Live verification remains on hold until release.

PR review found one more medium performance issue. A metadata-only save triggered a full scan of cached pairs inside the writer. The regression observed one unnecessary reconciliation before the patch and zero afterward. Reuse the pull projection's prior read and compare only the fields that change pins or ownership. The 295 focused tests, scale trace, Ruff, Pyright and dependency checks passed after this change.
