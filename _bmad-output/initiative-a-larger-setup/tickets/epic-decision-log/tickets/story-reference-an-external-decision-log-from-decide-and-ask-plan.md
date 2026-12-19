---
title: Reference an external decision log from decide and ask
type: feature
ticket: 97
created: '2026-12-19'
status: in-progress
baseline_revision: 'feb0c41890dc92cbbb761470218f557aec6ec2db'
route: full
route_source: auto
risk: high
review: ''
review_source: ''
lenses_ran: []
review_loop_iteration: 0
context: [AGENTS.md, _bmad-output/initiative-a-larger-setup/tickets/epic-decision-log/tickets/story-reference-an-external-decision-log-from-decide-and-ask.md]
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

Keep an authoritative decision or question in an external log without duplicating human words in Plotroom. Let a project opt in to recording a locator through the existing orchestrator commands. Keep the verified full copy as the default.

## Boundaries & Constraints

Use the authenticated project, existing writer and private search visibility. Keep entry identity, record provenance and the destination at write time. A locator cannot prove approval, settle an ask, count toward a decision goal or replace GitHub evidence. Never open the target. Use fixtures only.

## I/O & Edge-Case Matrix

| Scenario | Input | Outcome | Refusal |
|---|---|---|---|
| Reference | Configured file path or HTTPS pattern and valid ID | Return a labeled, unverified pointer | Reject mixed copy fields |
| Reopen | Pattern changed | Show the original destination | Reject changed reference retries |
| Pending ask | Optional time and option count | Evaluate known conditions only | Report missing metadata and unavailable GitHub checks |
| Unsafe input | Foreign project, traversal, disabled setting or unauthorized role | No write or location disclosure | Refuse atomically |

</frozen-after-approval>

## Code Map

Paths under `src/plotroom/` unless indicated.

- `app/{config,serve}.py` feed `core/catalog.py` per project. Keep its existing writer rules and the strict citations in `adapters/mcp/server.py`.
- `core/ledger.py` stores raw command arguments and replays before validation. Preserve existing copy-only retries. `core/{human_queue,asks}.py` check projected evidence before settlement.
- `core/unit_of_work.py` indexes records and reconciles asks. `adapters/store_sqlite/human_queue_sql.py` supplies goals exclusively from full decisions. Keep that query isolated.

## Tasks & Acceptance

- [x] Add failing cases in `tests/test_decision_log*.py` for the matrix, both transports, mixed search, backfill, default copies, goals and settlement.
- [x] Implement pure pattern and metadata checks, rendering and reference ask conditions in `core/decision_log.py`. Add dedicated operations in `adapters/store_sqlite/decision_log_sql.py`.
- [ ] After story 96 lands, merge main. Add an additive revision under `adapters/store_sqlite/migrations/versions/` and prove backup and upgrade in `tests/test_migrations.py`.
- [ ] Wire `ports/store.py`, SQLite `store.py` and `ledger_sql.py`, the unit of work, ledger, command handlers and project settings. Reconcile pending reference asks on write and tick independently of GitHub.
- [ ] Index identifiers only with private visibility in `core/search_sources.py` and SQLite `backfill_sql.py`. Preserve pending state across indexing.
- [ ] Update `README.md`, `docs/tools.md` and story status. Review adversarially and verify the integrated change before opening one PR.

### Acceptance Criteria

- Given two projects and a template change, when writing and reopening both variants, then references keep the original project location without I/O.
- Given a mixed ledger, when indexing and evaluating goals and asks, then only authorized readers see reference metadata, no copy exists for links and no pointer grants credit.
- Given default or enabled settings, when submitting and replaying full copies, then existing verbatim, author, search, options and settlement checks hold.
- Given malformed or unauthorized requests, when either command runs, then it discloses no destination and commits nothing.

## Implementation Notes

The first handoff stops after isolated new test files and new modules. Story 96 owns shared files until the coordinator confirms merge. Leave all existing source, migrations, docs, story, plan, git and integration checks to the parent lane until then. Report red integration tests and run standalone checks. Use temporary fixtures only, never real user settings or daemons. Follow the write-list for batch 6.

The isolated rules and SQLite adapter use a single `{entry_id}` placeholder and reject mixed reference and copy fields. Search can identify a reference by its `dec_ref_` or `ask_ref_` ID. The writer must validate reference fields even on retries because JSON booleans compare equal to some integers in Python. Keep the MCP copy text annotations as plain strings so the SDK preserves JSON-looking words verbatim.

Before integration, 46 existing human queue, transport and search tests and 57 standalone rules cases passed. The new ledger and configuration tests exposed the missing catalog parameter and setting validation as expected. Full verification follows the shared-file handoff.

## Plan Change Log

## Review Triage Log

## Design Notes

Use a closed reference object with an entry ID and optional ask metadata. Keep external records separate from the tables that assert verified words. Use explicit ask metadata so recording time never substitutes for posting time.

## Verification

- `uv run python -m pytest tests/test_decision_log*.py tests/test_human_queue.py tests/test_migrations.py` covers reference and upgrade fixtures.
- `uv run ruff check src tests`, `uv run ruff format --check src tests`, `uv run pyright`, `uv run python tests/depcheck.py` and `uv run python -m pytest -n 4 --dist worksteal` must pass after integration.
- Leave the live small-project comparison for the verification lane after release.
