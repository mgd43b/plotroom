---
title: Keep claims while work continues
type: feature
ticket: 92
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
context: [AGENTS.md, _bmad-output/initiative-a-larger-setup/tickets/epic-lane-activity/tickets/story-keep-claims-while-work-continues.md]
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

Path reservations and work assignments can disagree. Keep work with its lane while evidence remains and let the owner or orchestrator review a quiet claim before releasing it. Offer ready work only when all applicable holds are gone.

## Boundaries & Constraints

Default off. Use the project writer, typed fields, replay protection and host-bound GitHub reader. Never expire a claim, infer activity from prose, treat a delivery as evidence, infer legacy mappings, archive automatically or edit tickets. No live setup, merge or release.

## I/O & Edge-Case Matrix

| Situation | Expected behavior | Refusal |
|---|---|---|
| Two mapped items | Match reports by lane and canonical item, remote changes by mapped branch | Wrong worker or unrelated item |
| Hint or scheduled poll | Verify through GitHub even without a PR | Hold on stale, partial or ambiguous evidence |
| Unpushed work | Preserve through restart until worker clears it | Block release and competing assignment |
| Full quiet window | One durable proposal, explicit confirmation, audit | Reject stale proposal or resumed activity |
| Shared paths or aliases | Reconcile both holds together | Path removal alone cannot release unfinished work |

</frozen-after-approval>

## Code Map

Paths under src/plotroom unless stated otherwise.

- `core/catalog.py`, `core/ledger.py` and `core/unit_of_work.py` enforce owns_lane, command receipts, one writer and core.tick. Reuse the two-pass live read pattern outside the transaction. `core/intake.py` deduplicates session messages.
- `core/lanes.py` owns branch resolution, _held_items and _archive. `core/work_items.py` currently filters raw refs. Reuse issue_key and Checklist.finished. Preserve unrelated next items and overlap updates through delete_claims.
- `adapters/github/details.py` owns scheduled and forced reads. Reuse GitHubReadClient, RateBudget, host and credential from `app/serve.py`. Preserve cooldown, floor and gate reserve.

## Tasks & Acceptance

- [x] Add failing fake-clock and GitHub double cases in `tests/test_claim_activity*.py`. Build isolated activity, quiet-window and branch observation modules in `core/` and `adapters/github/` before integrating.
- [x] After story 91 lands, merge main. Extend `ports/store.py`, `adapters/store_sqlite/` and its migrations for item links, observations and vetoes. Use durable next items and command receipts for proposal and release history. Test backup and upgrade in `tests/test_migrations.py`.
- [x] Wire the optional window in `app/{config,serve}.py`, verify scheduled and signed wake reads in `adapters/github/{webhook,wake,details}.py`, and reconcile proposals on ticks in `core/{ledger,unit_of_work}.py`.
- [x] Extend `core/{catalog,claims,intake,lanes,work_items}.py` and `adapters/mcp/server.py` for explicit mappings, typed worker reports independent of the policy, authorized confirmation and consistent holds. Exercise both transports and concurrent writers.
- [x] Document usage, defaults and migration in `README.md` and `docs/tools.md`. Update story status only.

### Acceptance criteria

1. Given two items, when each scoped signal arrives alone, then its claim survives and a replay or sibling report cannot reset its clock.
2. Given missed or duplicate hints, when polling, then only API-confirmed branch changes count and unavailable sources keep ownership.
3. Given a worker veto, when restarting or racing confirmation, then no release succeeds until that worker clears it.
4. Given sustained quiet, when ticks and confirmations repeat, then one proposal and at most one authorized release record the actor, time, paths, window and observations.
5. Given mixed readiness, aliases and checklist states, when next and competing starts run, then they agree on free work and unrelated alerts remain visible.
6. Given a small github.com setup without the setting, when ticks pass, then existing claims, overlaps, refusals and suggestions stay unchanged.

## Implementation Notes

The first pass ends at the story 91 coordination gate. Build and test new isolated modules and fixtures only. Leave every existing source, test, migration and doc untouched until the coordinator gives the handoff and the merge is verified. No remote operations, commits, running daemon or access to user configuration. Use temporary directories and mock transports. Run focused checks only until integration.

The isolated pass uses typed worker events and explicit item-to-branch links. A new head, a gap in coverage or the end of an open PR starts a fresh observation window. A group of items connected by shared paths gets one proposal. An unmapped path prevents inferring which assignments could be freed. A proposal includes the paths and items to review. The confirmation result adds the actor, time and last worker and branch evidence for the command receipt.

The temporary SQLite fixture pins the small project defaults. The in-memory writer fixture exercises competing confirmations and competing starts using issue aliases. These checks do not cover the new schema, command registration or live-read orchestration. Finish those checks after the handoff, including a worker report during the external read and a restart with an outstanding veto.

After the handoff I verified the merge of story 91, merged main and based 0034 on 0033. The release command requires the proposal ID and the complete path set. Authorize before requesting fresh branch evidence, commit the observation even on refusal, then recheck the proposal inside the writer. Claim links cascade on path deletion. A worker veto persists across restart and removing the setting. The worker can still clear it. The report projection accepts only newly stored worker messages and lane updates.

Story 93 can use `ItemActivity.for_item` for canonical lane assignments and `ItemActivity.reported` for the worker event projection. The ledger calls `record_item_activity` only on accepted inputs. The two sources use `core.lane_update` with `args.lane` and `args.item`, and `claude.session_message` with the bound lane ID and typed worker and item fields. The release policy is separate from both.

## Plan Change Log

## Review Triage Log

Quick and adversarial inspection identified seven high and two medium findings, including three overlapping reports. All route to patches.

| Lens | Verdict | Evidence and correction |
|---|---|---|
| Quick | Medium | The last step uses a separate SQL update. Refresh idle suggestions when it succeeds. |
| Quick | High | A finished lane could restore its holds via an unmapped path. Check competing assignments before accepting the path. |
| Quick | High | Both transports accepted a string as false. Require a strict boolean for the worker veto. |
| Quick | High | Rate limiting during the PR read left the preceding quiet span intact. Persist a failed observation for an interrupted branch. |
| Quick | High | The waiting alert kept a released item. Refresh the lane context in the release transaction. |
| Adversarial | High | Adding a legacy claim after reassignment could also block the new worker's veto. Refuse the conflicting hold and test that worker's report. |
| Adversarial | High | A reverted tip after a failed second request could leave an old proposal usable. Test the failure followed by a successful read of the old tip. |
| Adversarial | Medium | A completed or moved step did not immediately change the suggestion. Exercise completion without a tick. |
| Adversarial | High | A changed repository and a same-named branch mixed two sources and interrupted polling. Scope the observations to the repository. |

Additional regression checks cover a PR observed between two branch reads, removal of the quiet window while a veto is active, and the unchanged webhook queue constructor. No findings were deferred.

Two PR review findings were confirmed and patched. Nondefault pushes for unrelated branches were entering the forced poll queue. The writer now publishes committed branch mappings on startup and after changes, so the webhook receiver filters the hint before scheduling. A release request containing a missing path could also trip another item’s veto. The guard and deletion now use the same matched paths. Regression tests reproduced both failures before the corrections.

## Design Notes

Treat the first complete remote read as a baseline. An unchanged head does not renew the window. An open PR protects work through its lifetime. Revalidate ownership and evidence after external reads in the same transaction that releases work.

## Verification

After review, all 3,743 local tests passed on Python 3.14.10, including the 58 claim activity tests. Ruff lint and format, the core dependency check, Pyright for both CI Python versions and the diff check passed. The upgrade fixture verified the backup at 0033 and a single head at 0034. The live small-project check belongs to the verification lane after the initiative release.

- `uv run --frozen python -m pytest -q tests/test_claim_activity*.py` exercises the matrix.
- `uv run --frozen python -m pytest -n 4 -q`, `uv run --frozen ruff check`, `uv run --frozen ruff format --check`, `uv run --frozen pyright` and `git diff --check` pass on the integrated branch.
