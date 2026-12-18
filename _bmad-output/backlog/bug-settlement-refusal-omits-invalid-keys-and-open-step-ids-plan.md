---
title: 'Settlement refusal omits invalid keys and open step IDs'
type: bugfix
ticket: '88'
created: '2026-12-17'
status: built
baseline_revision: 'b7084bd05378e1da458ea616231866a7119dae28'
route: oneshot
route_source: auto
risk: low
review: quick
review_source: pinned
lenses_ran: [quick, adversarial]
review_loop_iteration: 0
context: ['AGENTS.md', '_bmad-output/backlog/bug-settlement-refusal-omits-invalid-keys-and-open-step-ids.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem** — Refs #501. After supplying evidence for a completed step, the orchestrator needs another preview to discover which keys are valid.

**Approach** — Keep the existing `invalid` refusal and report the unmatched evidence keys alongside the sorted open step IDs. Bound both lists and each displayed key. Preserve the ledger, the MCP envelope and existing retry behavior.

</frozen-after-approval>

## Implementation Notes

One refusal in `src/plotroom/core/lanes.py` already has both sets. `LedgerError` and the MCP error envelope carry only a code and message. Leave the validation order and archive path intact. In `tests/test_archive_settle.py`, compare SQLite dumps around rejections and repeat an identical call after reopening the ledger. Document the limits and retry semantics in `docs/tools.md`.

The formatter selects ten entries from each group, orders integer IDs before strings and quotes each key as JSON after taking at most 64 characters. It escapes control characters and never includes evidence values. In `tests/test_epic6_e2e.py`, HTTP and stdio clients check the exact error on a repeated request.

The ledger looks up successful receipts before dispatch. A handler refusal aborts the transaction before a receipt exists. Repeating the request after a restart with unchanged steps reproduces the original refusal. A changed lane is evaluated again. Preserving a historical error across changes would require recording it, outside the no-write constraint.

## Plan Change Log

## Review Triage Log

Quick review found no defects. Adversarial review found two low-impact test gaps. PR review found one medium-impact documentation issue. All three were addressed. No high, false or unverified findings.

- Low, patched. One follow-up could not prove lexical ordering. Move two steps in reverse ID order with distinct timestamps and check the refusal.
- Low, patched. The guide check could miss removal of the example. Assert the correction example in `tests/test_docs_setup.py`.
- Medium, patched during PR review. A new open PR can change a refusal even with unchanged steps. Clarify the ledger recheck in the guide and verify that the same request ID returns `conflict` after observing an open PR on the branch.

## Verification

The original message failed the ledger and transport regressions. The full Python 3.14 suite passed 3,541 tests before the final coverage additions. All 68 focused tests passed afterward, along with the static checks. A separate formatter check covered 500 shuffled inputs and 10,000 long keys.

- `uv run python -m pytest tests/test_archive_settle.py tests/test_docs_setup.py tests/test_epic6_e2e.py` covers the refusal, retries, successful receipt replay and guide.
- `uv run ruff check src tests`, `uv run ruff format --check src tests`, `uv run pyright` and `uv run python tests/depcheck.py` should pass.
- `uv run python -m pytest -n 4 --dist worksteal` and `git diff --check` should pass.
