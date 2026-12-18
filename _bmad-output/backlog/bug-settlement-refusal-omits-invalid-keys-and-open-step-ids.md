---
id: 88
type: bug
title: "Settlement refusal omits invalid keys and open step IDs"
parent: none
covers: []
after: []
assignee: ""
refined: true
hitl: false
risk: low
severity: P2
tracker_id: "501"
remote: "https://github.com/mgd43b/plotroom/issues/501"
tracker_status: in-progress
---

# Settlement refusal omits invalid keys and open step IDs

## Description

During a 0.10.0 check on a private consumer repository, the orchestrator supplied evidence for a completed step. The refusal forced another preview to discover which step was still open. The message should identify the rejected keys and the open step IDs.

## Reproduction

1. In a temporary ledger, confirm a merge with checklist steps 1 and 2. Complete step 1.
2. As the orchestrator, call `lane_archive_settle` with a reason, a fresh request ID and evidence keyed by `"1"`.
3. Observe `invalid` with "evidence keys must identify open steps on this lane". Expect the message to identify `"1"` as invalid and `"2"` as open.

## Cause Hypothesis

The evidence check appears to discard the difference between the supplied keys and the open step IDs when explaining the refusal.

## Acceptance Criteria

1. **Identify the mismatch**
   **Given** a merged lane with open steps
   **When** evidence includes a completed or unknown key, alone or alongside valid keys
   **Then** the whole call returns `invalid` and lists only unmatched keys as invalid
   **And** a second list shows all open IDs in order, numeric checklist IDs first and then follow-up IDs in lexical order.
2. **Bound both lists**
   **Given** many keys, many steps or a very long key
   **When** the tool refuses the request
   **Then** the message limits each list to ten entries, gives the number omitted from each shortened list and marks clipped keys.
3. **Retry without side effects**
   **Given** the refused request and unchanged lane state
   **When** the orchestrator repeats it with the same `request_id`
   **Then** the identical code and message return and neither call writes anything.
4. **Verify and document**
   **Given** the regression suite and tools guide
   **When** the checks run and an operator reads the settlement section
   **Then** tests cover the reproduction, mixed keys, bounds and retry, and the guide explains how to correct the request.
5. **Or show no change is necessary**
   **Given** the reproduction on the current version
   **When** all expected behavior already holds
   **Then** record the proof in Notes in place of a change.

Verify: Compare temporary ledger contents before and after both refusals. Confirm a successful settlement still replays after reopening the ledger.

## Boundaries

- Preserve validation, the error envelope and successful settlement behavior. No new receipts, ledger migration, live changes or release.

## References

- parent — none
- related — _bmad-output/backlog/story-archive-a-merged-lane-and-settle-its-open-steps.md, Requirements 4 and 6 (Refs #499)
- docs — docs/tools.md, Settle obsolete steps

## Notes

- Decision: 2026-12-17, approved for one ticket, one issue and one implementation PR.
- Reproduced on 0.10.0. A refusal leaves the ledger unchanged. After completing step 2, the same request returns the current no-open-steps conflict. Only successful commands have replay receipts.
- Risk: low, because the change affects only the explanation of an existing refusal.
- Severity: P2, because another preview provides a workaround.
