---
title: Reference an external decision log from decide and ask
type: feature
ticket: 97
created: '2026-12-19'
status: built
baseline_revision: 'feb0c41890dc92cbbb761470218f557aec6ec2db'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick, adversarial]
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
- [x] After story 96 lands, merge main. Add an additive revision under `adapters/store_sqlite/migrations/versions/` and prove backup and upgrade in `tests/test_migrations.py`.
- [x] Wire `ports/store.py`, SQLite `store.py` and `ledger_sql.py`, the unit of work, ledger, command handlers and project settings. Reconcile pending reference asks on write and tick independently of GitHub.
- [x] Index identifiers only with private visibility in `core/search_sources.py` and SQLite `backfill_sql.py`. Preserve pending state across indexing.
- [x] Update `README.md`, `docs/tools.md` and story status. Review adversarially and verify the integrated change before opening one PR.

### Acceptance Criteria

- Given two projects and a template change, when writing and reopening both variants, then references keep the original project location without I/O.
- Given a mixed ledger, when indexing and evaluating goals and asks, then only authorized readers see reference metadata, no copy exists for links and no pointer grants credit.
- Given default or enabled settings, when submitting and replaying full copies, then existing verbatim, author, search, options and settlement checks hold.
- Given malformed or unauthorized requests, when either command runs, then it discloses no destination and commits nothing.

## Implementation Notes

The first handoff stops after isolated new test files and new modules. Story 96 owns shared files until the coordinator confirms merge. Leave all existing source, migrations, docs, story, plan, git and integration checks to the parent lane until then. Report red integration tests and run standalone checks. Use temporary fixtures only, never real user settings or daemons. Follow the write-list for batch 6.

The isolated rules and SQLite adapter use a single `{entry_id}` placeholder and reject mixed reference and copy fields. Search can identify a reference by its `dec_ref_` or `ask_ref_` ID. The writer must validate reference fields even on retries because JSON booleans compare equal to some integers in Python. Keep the MCP copy text annotations as plain strings so the SDK preserves JSON-looking words verbatim.

Before integration, 46 existing human queue, transport and search tests and 57 standalone rules cases passed. The new ledger and configuration tests exposed the missing catalog parameter and setting validation as expected. Full verification follows the shared-file handoff.

After merging story 96, added revision `0039` on `0038`. The separate table references only verified decisions for settlement. The configured catalog accepts the reference form, and the default MCP server retains the full-copy signatures. A legacy upgrade test caught an unconditional tick read of the new table. Ticks now refresh references only in opted-in projects. Each private search kind pages full copies and entry IDs together. A separate checkpoint had delayed semantic search after the copy checkpoint completed.

## Plan Change Log

## Review Triage Log

Six findings across two reviews. All six were medium severity and patched. No high, low, false, uncertain or deferred findings.

| Review | Finding | Evidence and action |
|---|---|---|
| Quick | Project discovery | A plain project advertised optional copy fields when its neighbor opted in. Use its original tool schemas and test both projects in one daemon. |
| Quick | Disabled retries | A saved receipt returned its locator after removing the pattern. Check project opt-in before returning it. |
| Quick | Encoded object | HTTP and stdio accepted a JSON string containing a reference. Validate the raw object before SDK parsing. |
| Quick | Early dates | Platform-specific year padding could produce an unreadable posting time. Use UTC ISO formatting and exercise year 0001. |
| Adversarial | Reference shape | SDK pre-parsing bypassed object validation on fresh calls and retries. The dispatch guard covers both commands before receipt lookup. |
| Adversarial | Opt-out | Both commands replayed a disabled project's receipt. Regression coverage now checks refusal and separate access to historical lists. |

## Design Notes

Use a closed reference object with an entry ID and optional ask metadata. Keep external records separate from the tables that assert verified words. Use explicit ask metadata so recording time never substitutes for posting time.

## Verification

The final Python 3.14 run passed all 3,978 tests, including 138 targeted cases for decision logs, human queue behavior and migrations. Ruff lint and formatting, Pyright and the dependency check passed.

- `uv run python -m pytest tests/test_decision_log*.py tests/test_human_queue.py tests/test_migrations.py` covers reference and upgrade fixtures.
- `uv run ruff check src tests`, `uv run ruff format --check src tests`, `uv run pyright`, `uv run python tests/depcheck.py` and `uv run python -m pytest -n 4 --dist worksteal` must pass after integration.
- Leave the live small-project comparison for the verification lane after release.
