---
title: "Exercise delayed train recovery and worker pages together"
type: chore
ticket: 114
created: '2026-12-19'
status: built
baseline_revision: '570fe8350d2e7ab14b865e1226619ec1779376c4'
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

A combined restart probe has no lasting CI protection. Exercise the real scale projection, queue gate, conflict monitor and work-item evidence against a single migrated ledger, with a deterministic delayed merge and two restarts.

## Boundaries & Constraints

Add the fixture only to `tests/test_larger_setup_reconnect.py`. Keep separate suites and production code unchanged. Use temporary storage, fake clocks, injected observations and doubles only. No live provider, queue, daemon, user configuration, release, commit or push. The lane owns plan updates and documentation.

## I/O & Edge-Case Matrix

| Scenario | Input | Expected behavior | Error handling |
|---|---|---|---|
| Candidate | 150 open PRs, 2 and 149 pass as a train | PR 3 conflicts only with their combined candidate | No early remerge |
| Incomplete merges | One write, both members merged without SHAs and tip advances beyond candidate | No confirmed landing or final member events | No new write |
| Reconnect | Reopen and enrich both rows with the candidate SHA, confirm ancestry | Landed with one gated observation per member | No duplicate write |
| Replay | Second reopen and identical observations | Same events, landing and recipient IDs | Reject cross-delivery |
| Tight budget | Each role at 256 and 2,000 tokens | Each serialized envelope fits and identities survive omitted details | Follow every continuation |

</frozen-after-approval>

## Code Map

- `tests/test_github_scale.py` provides Host(150), rig, mock transport and confirmations. Use one directory and the fixture project throughout. The rig uses the repository in `tests/test_merge_controller_e2e.py`. Inject the checker and evidence catalog locally at construction if necessary. Avoid changing shared doubles. Reuse the original clock.
- `tests/test_trains.py` has LIMITS, PASS, QueueDouble and the enterprise train example. Scope the double's repository assertion to the common fixture repository. Keep a single trace across reopens. Confirm the warning for the waiting lane. Limit the comparison loop to needed work, with a deterministic failure bound.
- `tests/test_conflicts.py` has Mirror and ancestry pairs. Restrict the collision to the exact unordered pair of PR 3's head and this candidate. `tests/test_evidence.py` supplies Source and POLICY. Adapt the project and repository, assign #17 to the waiting lane, route its local test-suite check to a tests lane, and sync through the ledger.
- `src/plotroom/core/trains.py` defers landing beyond the candidate until both exact SHAs arrive. `core/merge_controller.py` distinguishes pending and confirmed observations. Count per-member events over the complete relevant event range, including duplicates.
- Mirror the board reads in `src/plotroom/adapters/mcp/server.py` using snapshot_observation, read_next, render_snapshot and render_next. Use `core/snapshot.py` serialization with the success envelope and estimate_tokens.

## Tasks & Acceptance

- [x] Build the combined fixture in `tests/test_larger_setup_reconnect.py` with real migrated SQLite, doubles and a single simulated queue write. Check the warning, then inject missing SHAs and the advanced tip before shutting down.
- [x] Verify recovery and replay against the same database and queue trace. Assert actual train state, per-member classifications and counts after both reopens.
- [x] Exercise both role filters for both workers at both budgets after each restart. Check snapshot visibility and follow filtered next offsets, using IDs even on minimal rows. Verify stable IDs and no cross-delivery.
- [x] Link the fixture from `README.md` in the lane documentation pass.

Given missing SHAs, when main advances, then the train cannot report a confirmed landing. Given the same ledger, when SHAs arrive and replay, then one train lands and one gated observation per member survives with one write. Given either budget, when each role reads its pages after each restart, then the waiting worker alone finds one remerge_now and the tests worker alone finds one evidence_request. Each serialized reply fits.

## Implementation Notes

The one-database fixture passed on Python 3.14. Ruff and Pyright passed. Temporary faults in candidate identity, landing timing, duplicate writes, member receipts, budgets, delivery and ID stability each broke an assertion. The two filters each have one expected recipient row, so the test follows continuations without manufacturing extra prompts.

## Plan Change Log

## Review Triage Log

Two medium gaps patched, neither deferred.

- The first initialization could have accepted a landing before enrichment. Check pending history and no remerge prompt again before supplying the SHAs.
- Summary counts alone could hide missing or duplicate rows. Check the exact full-size snapshot ID and any visible minimal row, plus all filtered IDs at both budgets.

## Verification

- `uv run --frozen python -m pytest -q tests/test_larger_setup_reconnect.py` must pass in ordinary discovery without live resources. Check that each acceptance assertion detects a corresponding fault with temporary mutations.
- Run Ruff and Pyright on the new fixture. The lane verifies the surrounding suites.

## Code Review

### 2026-12-19

- [x] Checked the persisted landing history and both recipient IDs immediately after the second initialization, before replay could repair a missing observation.

Each recipient has exactly one expected item of its kind. The scenario follows any continuation it receives. The multiple-item and omitted-detail case remains covered separately by `tests/test_snapshot.py`.
