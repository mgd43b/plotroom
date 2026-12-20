---
title: "Check the destination of a delayed train hold"
type: feature
ticket: 111
created: '2026-12-19'
status: built
baseline_revision: '03036beec097cf78097cff7de634013a060f7674'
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

A delayed train hold can reach another session after routing changes. Bind the failed
candidate and PR to their intended lane and destination. At delivery, prove the route
still identifies that session or send the orchestrator one actionable review item.

## Boundaries & Constraints

Keep queue dispositions, independent stacks, gates, disabled defaults and unrelated sends
unchanged. Use temporary fixtures and transport doubles only. Never access a running
daemon or user configuration. No release, remote actions or commits during implementation.

## I/O & Edge-Case Matrix

| Scenario | Input | Expected effect | Failure handling |
|---|---|---|---|
| Shared worker at failure | Other lane archived before dispatch, original lane uniquely owns route | One hold naming PR and candidate to original session | Require positive identity |
| Unsafe dispatch | Both lanes active, explicitly shared worker, archived owner, missing or changed address, board or channel, reused route | No delivery | One train_failure_review with lane, PR and candidate |
| Delayed transport | Ownership changes during registration or after staging | No stale grant or send | Refer unsafe hold for review |
| Restart | Same failure and delivery repeated after success or referral | Same logical effect, distinct later candidate eligible | No second send or item |

</frozen-after-approval>

## Code Map

- `src/plotroom/core/trains.py` owns TrainQueue._remove and the existing stable send key.
  Preserve that identity. Pin structured lane, worker, route, board, PR, head and candidate
  in the existing action payload. Legacy sends lack proof and must fail safely.
- `core/ledger.py` creates the queue and both writer contexts. Pass current routing facts
  from the catalog and the configured relay board in `app/serve.py` through focused
  `core/unit_of_work.py` changes. Keep this independent of optional pickup tracking.
- `core/pickup.py` demonstrates the sole active lane and shared token rules. A worker-wide
  mapping cannot distinguish multiple sessions. Use owning_lane and current PR evidence.
  `adapters/store_sqlite/trains_sql.py` can retrieve action payload by key through
  TrainStore for lease checks. No schema change or broad store port changes needed.
- `app/runtime.py` dispatches locally. `adapters/switchboard.py` serializes a bounded send
  under the writer after registration. `core/bridge.py` leases directly and `core/outbox.py`
  leases staged messages. Check both initial and replayed authority (pickup.replay_lease).

## Tasks & Acceptance

- [x] Add failing tests in `tests/test_trains.py` or a focused sibling using stack, temporary
  SQLite, a runtime transport trace and real lease commands. Cover every matrix row.
- [x] Pin the hold in `core/trains.py`. Share a small validation and escalation helper across
  runtime, local relay and leases. Keep the send key as the transport idempotency key.
- [x] Guard against a live bridge lease crossing into a local retry. Complete suppressed
  actions and retire stale outbox messages atomically with review. Replayed receipts
  cannot grant expired, completed or unsafe delivery. Do not expose private routes in items.
- [x] Update `docs/tools.md` to explain when the orchestrator must route the hold.

Given two lanes sharing a worker, when the route becomes unique for the intended lane,
then only that session receives the hold. Given an unverifiable route, when dispatch
resumes, then the trace stays empty and the orchestrator sees one routing item. Given either
outcome, when failure and delivery replay across restarts, then counts stay fixed and
a different failed candidate can still produce its own hold.

## Implementation Notes

The original implementation failed 22 transport checks. The action now holds structured
pins and the writer reads them again at dispatch and lease replay. Reuse the original
action key for delivery and the failure subject for review. Legacy text identifies a lane
for review only. A sender that already received a lease cannot be recalled.

## Plan Change Log

## Review Triage Log

Patched all three high findings. Four new regression cases failed before the patches.
All 134 tests including bridge coverage passed afterward, along with static checks.

- Outbox replay originally used a later time when retiring a rejected lease. Expiry
  between reads could leave a referred hold available. Use one lease timestamp.
- A final relay timeout originally recorded generic failure even when ownership changed
  during registration. Verify routing again before recording terminal failure.
- Staged desktop holds could outlive the drain and never reach the lease check. Inspect
  undelivered holds on startup and after lease expiry even without a drain.

Adversarial review produced three more patches, all reproduced before the changes.

- High. Competing declared owners of one PR allowed lane order to break the tie. Refer
  the hold when a second lane names the PR. Leave gate ownership alone.
- Medium. Disabling train tracking along with the drain hid staged holds. Reconcile
  existing rows independently of whether new trains are enabled, including after expiry.
- Medium. A slow first desktop lease check could return expired authority. Refuse the
  expired grant and let a new lease request acquire the message.

## Verification

- `uv run --frozen python -m pytest -q tests/test_train*.py tests/test_switchboard.py tests/test_pickup*.py tests/test_trigger_actions.py` should pass.
- `uv run --frozen ruff check src tests`, `uv run --frozen ruff format --check src tests`,
  `uv run --frozen pyright` and `uv run --frozen python tests/depcheck.py` should pass.
