---
id: 91
type: story
title: "Predict textual conflicts and prompt the waiting lane"
parent: epic-textual-conflicts
covers: [R1]
after: ["100.89", "100.90"]
refined: true
hitl: false
risk: high
tracker_id: "514"
remote: "https://github.com/mgd43b/plotroom/issues/514"
tracker_status: review
status: built
---

# Predict textual conflicts and prompt the waiting lane

## Description

PR diff versus claim globs, ticket moves and rule 4's changed paths are path checks. The existing merge notice tells the merged lane. The waiting lane needs to know when its blocker has landed.

Compare pinned PRs, the tip and queued candidates, then notify the waiting lane on landing.

## Requirements

1. **Compare every pair** (R1)
   **Given** temporary repositories with same-file clean edits, conflicting edits and a changed default branch
   **When** the project receives the open heads
   **Then** test-merge every head against the default tip and every unordered pair, reporting clean, conflict or unknown. A missing object, timeout or partial run never reports clean. Use only pinned objects from a trusted read-only mirror or fixture. No checkout, hooks, custom drivers or branch writes.
2. **Include queued candidates** (R1)
   **Given** a fake queue supplies an ordered candidate SHA that conflicts with a PR clean against individual heads
   **When** the comparison runs
   **Then** the queued-only collision names that candidate and its PRs. Expose this input to 94 and remove obsolete results when a candidate changes or leaves.
3. **Reuse only exact comparisons** (R1)
   **Given** the same project, input SHAs and merge context
   **When** a refresh repeats and then one head, base or candidate moves
   **Then** reuse unchanged comparisons, invalidate affected results and discard late results for old inputs. Bound concurrency and page detail so 150 PRs cannot block the writer or flood the board.
4. **Warn without assigning** (R1)
   **Given** a known collision
   **When** an orchestrator calls next, assigns a matching lane with lane_start or inspects merge_gate
   **Then** each surface names the colliding PRs. When a head appears only after assignment the item becomes visible then. The queue builder can avoid collisions without changing the fixed verdict.
5. **Notify once per landing** (R1)
   **Given** a waiting open PR and a colliding PR that lands
   **When** the merge SHA arrives, including after delayed enrichment, restart, duplicate poll and acknowledgment
   **Then** the waiting lane gets exactly one “re-merge now” item per waiting PR and landing. Target only the updated default branch, never an unlanded branch. Closing without merge raises none.

Verify: Use temporary Git histories and a candidate double to inspect warnings, cache misses and the single landing item.

**Verified when** the fixture tests pass in CI and, after release, the verification lane records the version and a before-and-after check on a live small github.com setup with the feature off. Compare path-overlap items and merge_gate output and check there are no comparison tasks or prompts.

## Boundaries

- This feature defaults to off. A small github.com setup works unchanged without new settings. Use a read-only isolated Git adapter behind a port. Keep claims, rule 4 and existing lane notices. C4, C7, C8, AD-1, AD-11, AD-16 and AD-18 permit advice only. Train storage belongs to 94.
- Ledger migration — yes. Persist comparisons, pending collision links and landing identities so removal from the open set cannot erase a delayed notice.
- Ship one feature PR with tests, a short section in docs/ and the README status update. Include a migration note and test backup and upgrade of an existing ledger.

## References

- parent — _bmad-output/initiative-a-larger-setup/tickets/epic-textual-conflicts/epic-textual-conflicts.md, Requirements R1
- guide — docs/tools.md, claims and merge_gate
- notices — docs/lane-merge-notices.md

## Notes

- Decision: 2026-12-19, approved lane order. Own the first migration in this batch and hand off the shared files and lane assignment changes to 92.

- Risk: high. A bad recommendation could direct a lane to the wrong base.
- Extra check: Repeat the test with two waiting lanes and a delayed merge SHA after restart.
