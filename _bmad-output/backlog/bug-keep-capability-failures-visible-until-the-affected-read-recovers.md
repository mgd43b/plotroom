---
id: 109
type: bug
title: "Keep capability failures visible until the affected read recovers"
parent: none
covers: []
after: []
refined: true
hitl: false
risk: medium
tracker_id: "538"
remote: "https://github.com/mgd43b/plotroom/issues/538"
tracker_status: backlog
---

# Keep capability failures visible until the affected read recovers

## Description

On GitHub Enterprise Server (GHES), an unrelated successful read can hide a capability failure. Generic REST errors can also send an operator looking for an API version problem without evidence.

## Reproduction

1. In the 150-PR scale fixture at `22c3348`, return a GraphQL field error for one PR alias in the first batch. Let a later batch for other PRs in the same repository succeed.
2. Inspect capabilities and gate results. The diagnosis can disappear while the affected PR still refuses for missing evidence.
3. Separately return generic REST 400 and 410 responses. Both are reported as `unsupported API version`.

## Cause Hypothesis

Batches sharing owner and repository can share an empty PR scope. A success then clears a different read's failure. The REST diagnosis appears to rely on status alone.

## Acceptance Criteria

1. **Keep the failing read visible**
   **Given** one missing field and unrelated healthy reads
   **When** another batch succeeds or the failed read returns another partial response
   **Then** the diagnosis remains visible. Only the affected PR refuses for the missing evidence. A fully observed eligible PR retains its verdict.
2. **Clear only recovered failures**
   **Given** two failed reads in the same repository
   **When** one succeeds with the previously missing field, even if the batch composition changed
   **Then** its diagnosis clears and the other remains until its own recovery.
3. **Distinguish version failures**
   **Given** generic 400 and 410 responses and a separate response with a confirmed incompatible API version
   **When** an operator inspects capabilities
   **Then** only the proven mismatch reports an unsupported version. Ambiguous errors retain useful status information without provider message text.
4. **Check the reproduction**
   **Given** the original fixture and the related cases above
   **When** the regression suite runs
   **Then** it detects the original defect and passes with the required behavior. If the current build already meets all criteria, record the revision and passing evidence in Notes in place of a change.

**Verified when** CI checks capability reports and per-PR verdicts after failure, unrelated success and recovery, and distinguishes both generic REST errors from a proven version mismatch.

## Boundaries

Keep evidence freshness, rate limits and authentication handling intact. Keep provider messages and credentials out of board output and logs.

## References

- parent — none
- retrospective — _bmad-output/initiative-a-larger-setup/tickets/epic-github-at-scale/epic-github-at-scale-retrospective.md, Findings and Behavior verification
- write-list — _bmad-output/initiative-a-larger-setup/tickets/write-list-2026-12-19-retrospective-candidates.md, G1

## Notes

- Risk: medium. A misleading recovery or version diagnosis can delay restoration of a required read.
