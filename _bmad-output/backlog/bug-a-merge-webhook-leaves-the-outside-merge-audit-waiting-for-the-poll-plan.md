---
title: 'Read the merge record in a webhook-woken read of a merged PR'
type: bugfix
ticket: '75'
created: '2026-12-10'
status: built
baseline_revision: 'd2e69aa689f8f896f7dc0c639c151a81bde14922'
route: oneshot
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context: ['AGENTS.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Backlog 75 (#470). Live on 0.8.0, a signed `pull_request` `closed` delivery for a PR merged outside the
gate woke a read that recorded `github.pr_merged` and `core.merge_observation_pending`, and no audit ran until the
next scheduled pass. Plotroom's REST reads send `X-GitHub-Api-Version: 2026-03-10`, which removes `merge_commit_sha`
from every pull request payload, so the targeted read cannot learn the merge commit. Only the GraphQL merge-record read
supplies it, and a forced pass leaves that read to the scheduled one. The issue body's first hypothesis (statuses
read only for open PRs) was already fixed by the plan for #453–#470 and its test.

**Approach:** When the woken read of one PR finds it merged with its merge record incomplete, read that PR's merge
record (GraphQL) and apply it before deciding which heads need statuses, so the observation completes, the merge
review is queued and the same read judges it. That read never ends or spends the scheduled retries: it neither
exhausts nor counts toward the backfill's attempt limit. The REST fallback inside the merge-record read asks for
`2022-11-28`, the only version that still returns `merge_commit_sha`. Queuing a merge review reopens that PR's
detail mark when a read had already stamped it, because under 2026-03-10 the scheduled pass stamps a merged PR before
its merge record arrives; without this, the review never gets its statuses read and ends `unreadable` after an hour.

</frozen-after-approval>

## Implementation Notes

Oneshot: narrow changes in four source files plus their tests, about 100 lines of code.

- `src/plotroom/adapters/github/details.py`: `_forced_pull` reads the merge record (`_woken_merge_record`) of a
  merged PR whose record is incomplete, before it computes the heads that need statuses. A rate limit is raised; a
  stop (`ForcedReadStopped`, not a read error) propagates; any read error is logged at info and leaves the PR to the
  scheduled pass.
- `src/plotroom/core/github.py`: `apply_woken_merge_record` adds the record without touching the backfill's attempt
  cursor; `_recorded_merge` is shared with `apply_merge_sha_backfill`.
- `src/plotroom/adapters/github/read.py`: `API_VERSION` and `MERGE_COMMIT_API_VERSION`; `get` and `_read` take an
  `api_version`; the merge record's REST fallback asks for 2022-11-28. Before this, that fallback always raised
  `KeyError` on `merge_commit_sha` and was counted as a conclusive failed attempt.
- `src/plotroom/core/outside_merge.py`: `queue_merge_review` replaces a stamped detail mark with `REVIEW_WAIT`.
- Surprise: a scratch run with the REST payload as GitHub really sends it showed the scheduled path alone never
  judged an outside merge either (it ended `unreadable` after the one-hour deadline). The existing scheduled test
  passed only because its mock still sent `merge_commit_sha` in the list. Added a test for the scheduled path.
- The issue body's first hypothesis was already fixed by `plan-gh-453-...-470-merge-gate-and-audit.md`
  (`test_a_merge_webhook_read_judges_the_merge_without_waiting_for_the_poll`).
- Three new test functions in `tests/test_merge_audit_and_commit_reads.py` (four cases) and the three
  `test_explicit_rest_fallback_uses_provider_oid` cases, whose mock now omits the field, fail on main's `src` and pass
  with the fix.
- Outside this ticket, by the lane brief: the `ci_log` tool docstring (backlog 82, drafted in the same PR) was to be
  fixed here if it was a one-line text change.
- API pin audit (GitHub's breaking-changes list for 2026-03-10, checked against the live API): only
  `merge_commit_sha` matters to Plotroom. Issue rows keep `pull_request`; Plotroom reads `assignees`, never the
  removed singular `assignee`; it reads no `has_downloads`, `rate`, or workflow dispatch.

## Review Triage Log

Quick lens, pass 1: 2 medium, 2 low, 1 false.
- medium, patch: `docs/features.md` still called merge records history for PRs merged before the daemon saw them,
  and did not say the backfill waits under twice the rate floor. Reworded. The gating itself predates this change
  and is deferred (`deferred-work.md`).
- medium, patch: `_forced_pull` read the record whenever it was incomplete, so a merger GitHub never names (a
  deleted account) meant one read per delivery for good. It now reads only when the merge commit is missing, which
  is all the audit needs.
- low, patch: the write-list said this lane fixed #344; it confirmed #344 was already fixed by #346. Reworded.
- low, patch: the API version was a constant in `read.py` only; `API_VERSION` and `MERGE_COMMIT_API_VERSION` now
  live in `adapters/github/__init__.py` and every request uses them.
- false: the `ci_log` docstring is outside the plan. The lane brief asked for it to be fixed in this PR if it was a
  one-line text change, and backlog 82 records that.

Quick lens, pass 2 (on 99a81dc; three findings repeat pass 1 and were already patched): 2 low, 1 false.
- low, patch: the plan's test count was wrong. Corrected above.
- low, patch: the comment in `queue_merge_review` said every other mark is read again already; a JUnit hold
  waits for its held read to turn into a review mark first. Comment reworded; the path is correct.
- false: `Refs #344` on the first commit. The lane brief requires `Refs #344` on this PR, which confirms #344.

## Verification

**Commands:**
- `uv run pytest tests/test_merge_audit_and_commit_reads.py tests/test_merge_sha_backfill.py tests/test_outside_merge.py tests/test_github_webhooks.py -q` -- expected: pass
- `uv run pytest -n auto --dist worksteal -q` -- expected: pass
- `uv run ruff check src tests && uv run ruff format --check src tests && uv run pyright` -- expected: clean
