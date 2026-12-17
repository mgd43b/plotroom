---
title: 'Archive a merged lane and settle its open steps'
type: feature
ticket: '87'
created: '2026-12-17'
status: built
baseline_revision: '13318a003674c5c8e4c2022d54e521624e365eb9'
route: full
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick, adversarial]
review_loop_iteration: 0
context: ['AGENTS.md', '_bmad-output/backlog/story-archive-a-merged-lane-and-settle-its-open-steps.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem** — Refs #499. Clearing old merged lanes one step at a time is costly and marking obsolete steps done would misstate their history.

**Approach** — Add orchestrator-only `lane_archive_settle(lane, reason, request_id, evidence?)` and read-only `lane_archive_preview(lanes)`. Separate names keep ordinary archive refusal intact and prevent a missing dry-run flag from writing. Only preview accepts several lanes so one reason and one retry key always refer to one decision.

## Boundaries & Constraints

- Require positive merge evidence in the project's ledger. No network reads. A missing PR cannot prove a merge. Recheck eligibility inside the write transaction even after preview.
- Preserve completions and moves. Never synthesize a completion, fire checklist-empty triggers or leave a reminder. No schema migration, daemon access or release.

## I/O & Edge-Case Matrix

| Scenario | Input or state | Result |
|---|---|---|
| Preview | One or more lane IDs | Per-lane open steps with selectors or a refusal. No writes or receipts. |
| Settle | Merged lane with open steps | Archive and return one settlement per open native and moved-in step. |
| Bad input | Absent or blank reason, blank evidence value, unknown or closed step key | Invalid, no partial changes. |
| Unsafe | Open PR including a later one, no merge, archived or no open work | Conflict. Use normal archive for empty lanes. |
| Missing | Unknown lane | Not found. |
| Wrong role | Any other role including observer | Forbidden on both tools. |
| Retry | Successful request ID after restart | Original result, no new events. |

</frozen-after-approval>

## Code Map

- `src/plotroom/core/lanes.py` owns current-lane checks and archive cleanup. Share the cleanup with ordinary archive. `merge_notices.py` retires both notice kinds. Clear active and snoozed reminders by lane context.
- `src/plotroom/core/checklists.py` supplies stable one-based IDs and independent follow-up IDs. Use their string forms as evidence keys. Keep the original step, owner and ref with each settlement.
- `src/plotroom/core/ledger.py` records a lane-scoped command result in the same transaction and replays by role, command and request ID. Preview can use the read pattern in `_confirmed_head_merges` to avoid trigger evaluation.
- `src/plotroom/core/github.py` activates a matching checklist on merge. For a follow-up-only lane without a checklist, check the lane-bound merge event against the projected PR and a pre-merge opening, reopening or READY on this lane. A branch name alone can belong to earlier work.

## Tasks & Acceptance

- [x] `tests/test_archive_settle.py` — prove the matrix, persistence, rollback, cleanup and isolation on temporary SQLite ledgers, red first.
- [x] `src/plotroom/core/{lanes,checklists,unit_of_work}.py` — share eligibility and cleanup, validate all evidence before writes and distinguish settled steps on ledger reads.
- [x] `src/plotroom/core/{catalog,ledger}.py` and `src/plotroom/adapters/mcp/server.py` — expose the write and preview. Update `src/plotroom/adapters/store_sqlite/budgets_sql.py` to retain post-archive spend monitoring for either command.
- [x] `tests/test_transport_contract.py` and `tests/test_docs_setup.py` — pin both tool surfaces. Explain the calls, limits and record in `docs/tools.md` and link from `docs/features.md`.

Given a mix of completed, moved and open steps, when settlement commits, then the history distinguishes all three outcomes and the lane releases claims, proposals, merge notices and reminders. Given another lane, when one is settled, then the other retains its steps and items.

## Implementation Notes

Verification used temporary fixtures. The new ledger, documentation and transport tests failed against the original code. A simulated receipt failure rolled back cleanup and allowed the same request ID to succeed on retry. Both archive paths preserve the existing two-minute budget monitoring window.

The preview shares a single read of projected open PRs across all requested lanes. Numeric PR selectors use the existing JSON event query in the store and its test double. A synthetic 130-lane preview left the SQLite dump unchanged. Settling the 86 eligible lanes recorded 258 steps and exactly one receipt per lane, including a concurrent retry. HTTP and stdio fixtures exercise the full tool call and replay.

## Plan Change Log

PR review added a limit of 200 IDs per preview to bound the time spent on the writer while accommodating 130 lanes in one read. Duplicate IDs reuse one check. A lane can have multiple merge events, so follow-up eligibility walks them newest first using the existing lane index. READY establishes PR ownership even when a push changes the final head. The merge event must still match the stored final head. All four new regression cases failed on the first PR head and passed after these changes.

## Review Triage Log

Two high, three medium, two low, zero false and zero unverified findings, including duplicate reports.

| Review | Verdict | Evidence and action |
|---|---|---|
| Quick | High, patched | Delayed observation on a reused branch could credit the replacement lane. Require a link to that lane while the PR was open. |
| Quick | Medium, patched | A prior invalidated checklist can survive a new READY without steps. Check the new merge separately for independent follow-ups. |
| Quick | Low, docs | The delivery queue can still send worker messages. The request covers the board item and reminders. Clarify this limit. |
| Adversarial | High, patched | An ordinary archive can precede the merge poll. Test reassignment between the open and merged polls. |
| Adversarial | Medium, patched | The merge controller depends on CI configuration. Use PR history so a missing controller or delayed merge SHA cannot block confirmed work. |
| Adversarial | Medium, patched | A stale checklist could hide a later merge. Preserve any unresolved dropped-checklist item and exclude invalidated steps. |
| Adversarial | Low, docs | Routed messages use separate delivery queues. Document that clearing the merge items leaves queued notifications alone. |

## Design Notes

Keep the authoritative record in the existing command event. Its `settled` list pairs each step ID with the authenticated role, reason and optional evidence. Leave `completion_ref` null and project settlement distinctly so a user-supplied completion ref cannot masquerade as a settlement. The ledger already persists events and excludes archived lanes from reminder scans.

## Verification

After PR review all 3,538 tests passed on Python 3.14, including 77 focused tests. Seven isolated mutations each failed the corresponding regression test, covering reason and evidence validation, open PR and merge checks, recorded role, reminder cleanup and previous ownership. Static checks passed.

- `uv run python -m pytest tests/test_archive_settle.py tests/test_transport_contract.py tests/test_docs_setup.py tests/test_epic6_e2e.py`
- `uv run ruff check src tests`, `uv run ruff format --check src tests`, `uv run pyright`, `uv run python tests/depcheck.py`
- `uv run python -m pytest -n 4 --dist worksteal` and `git diff --check` should pass.
