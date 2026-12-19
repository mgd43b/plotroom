---
id: 110
type: bug
title: "Preserve the board when capability details exceed its budget"
parent: none
covers: []
after: []
refined: true
hitl: false
risk: medium
tracker_id: "539"
remote: "https://github.com/mgd43b/plotroom/issues/539"
tracker_status: backlog
---

# Preserve the board when capability details exceed its budget

## Description

A burst of GHES capability errors can make the entire board unavailable at the supported minimum budget. Operators still need a summary and a way to see that details were omitted.

## Reproduction

1. At `22c3348`, supply the GHES observer with 404s for Actions runs, workflows, jobs and artifacts, Git trees and blobs, check runs, annotations, sub-issues and milestones.
2. Call `render_snapshot` for 150 open PRs with a 256-token budget. Even without lanes the probe returns `unavailable`.
3. Repeat with one active lane and its details requested. Compare both replies with a roomy budget.

## Cause Hypothesis

The board counts full capability details against the summary before checking whether the first lane can fit. Existing poll compaction covers a separate field.

## Acceptance Criteria

1. **Retain the board**
   **Given** ten simultaneous failures and zero or one active lane
   **When** the caller requests a 256-token snapshot
   **Then** the serialized success reply fits, reports 150 open PRs and accurate lane and item counts, indicates degraded capabilities and signals any omitted detail.
2. **Make progress**
   **Given** multiple active lanes and the same failures
   **When** the caller follows lane offsets at the minimum budget
   **Then** each nonempty page includes at least one lane identity, advances and fits. Every lane appears once.
3. **Keep full detail available**
   **Given** the same capability report
   **When** the budget fits all details
   **Then** the board lists the original sanitized diagnoses without an omission warning for included details.
4. **Check the reproduction**
   **Given** the original fixture and the related cases above
   **When** the regression suite runs
   **Then** it detects the original defect and passes with the required behavior. If the current build already meets all criteria, record the revision and passing evidence in Notes in place of a change.

**Verified when** CI measures the complete serialized replies with the board's token estimator and checks the empty, active, paged and roomy cases.

## Boundaries

Preserve freshness, availability and gate semantics. Compact presentation must never imply that an unreadable capability recovered.

## References

- parent — none
- retrospective — _bmad-output/initiative-a-larger-setup/tickets/epic-github-at-scale/epic-github-at-scale-retrospective.md, Findings and Behavior verification
- write-list — _bmad-output/initiative-a-larger-setup/tickets/write-list-2026-12-19-retrospective-candidates.md, G2

## Notes

- Risk: medium. Losing the board hides active work during a provider failure.
