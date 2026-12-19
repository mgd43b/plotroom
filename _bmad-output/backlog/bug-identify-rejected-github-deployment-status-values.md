---
id: 115
type: bug
title: "Identify rejected GitHub deployment status values"
parent: none
covers: []
after: []
refined: true
hitl: false
risk: medium
tracker_id: "544"
remote: "https://github.com/mgd43b/plotroom/issues/544"
tracker_status: backlog
---

# Identify rejected GitHub deployment status values

## Description

Every poll on a private consumer repository reported about ten invalid deployment status rows. The warning hid the state, so neither the cause nor the number of affected deployments was known.

## Reproduction

1. The comparison from `ef608d3` to `22c3348` showed `GitHub deployment status row was invalid: unsupported deployment state`. The reader and validator were unchanged.
2. In a REST double for `/deployments/{id}/statuses`, place `waiting` between valid status rows and poll twice. Compare a second distinct rejected value. The warning groups rows by reason without naming either value.
3. Contrast the seven documented REST values, which already pass. The probe establishes that `waiting` is rejected. The actual value behind the observed warning remains unknown.

## Cause Hypothesis

The status reader passes the state string through unchanged. Grouping a generic validation failure by reason and count hides differences between rejected values.

## Acceptance Criteria

1. **Name the rejected value first**
   **Given** two distinct rejected state tokens and a repeat of one
   **When** the poll warns before any change to state handling
   **Then** the warning names each rejected state safely and reports counts by value for that poll. Capture a sanitized histogram or minimal response fixture to confirm the cause before choosing how to handle the value.
2. **Account for each real state**
   **Given** the diagnostic evidence and both GitHub references below
   **When** each documented or confirmed status is replayed
   **Then** accept it with its correct meaning or deliberately ignore it with a recorded reason. Preserve support for `error`, `failure`, `inactive`, `in_progress`, `pending`, `queued` and `success`. Cover GraphQL `WAITING` separately. Distinguish deployment-only `ABANDONED`, `ACTIVE` and `DESTROYED` from status rows.
3. **Isolate bad rows**
   **Given** valid neighbors, nonterminal states, any deliberately ignored values and an unknown or malformed row
   **When** the same history is polled again
   **Then** valid events appear once, ignored values cause no repeated invalid-row noise and unknowns remain diagnosable. No unknown or unfinished state creates a completion or a success.
4. **Check the reproduction**
   **Given** the original fixture and the related cases above
   **When** the regression suite runs
   **Then** it detects the original defect and passes with the required behavior. If the current build already meets all criteria, record the revision and passing evidence in Notes in place of a change.

**Verified when** CI demonstrates the value-specific warning first, then checks the documented handling table and replay against sanitized fixtures. Record which value the evidence confirms and keep any unconfirmed live cause explicit.

## Boundaries

Bound and sanitize untrusted values, including control characters and oversized strings. Never log raw payloads, URLs or credentials. Use fixtures only. No live access is authorized.

## References

- parent — none
- write-list — _bmad-output/initiative-a-larger-setup/tickets/write-list-2026-12-19-retrospective-candidates.md, P1
- REST — [Deployment statuses](https://docs.github.com/en/rest/deployments/statuses), About deployment statuses
- GraphQL — [DeploymentStatusState](https://docs.github.com/en/graphql/reference/deployments#deploymentstatusstate) and the separate `DeploymentState` enum

## Notes

- Risk: medium. A misclassified state can hide deployment progress or falsely report completion.
