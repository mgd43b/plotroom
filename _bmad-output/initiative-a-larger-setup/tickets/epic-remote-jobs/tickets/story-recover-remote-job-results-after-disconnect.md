---
id: 96
type: story
title: "Recover remote job results after disconnect"
parent: epic-remote-jobs
covers: [R1]
after: ["100.89", "100.90"]
refined: false
hitl: true
risk: high
---

# Recover remote job results after disconnect

## Description

A run report records an observation. A budget stop queues a worker message. Neither launches a remote process, retrieves a result file or cancels a job. The allowed automatic actions do not include remote execution.

Add durable job identity, detached launch, polling and guarded cancellation. Matt must choose the policy in Notes before implementation.

## Requirements

1. **Detach exactly once** (R1)
   **Given** an explicit orchestrator request for an allowed job on a configured host alias
   **When** the selected executor starts a detached job on the host double and its reply is lost
   **Then** the job survives disconnect. Recover the same job by stable request identity and record job ID, host alias, log path, result-file path and state once. Uncertain launch status requires reconciliation before another start.
2. **Collect on reconnect** (R1)
   **Given** a job finishes while the orchestrator is disconnected
   **When** polling resumes after restart through temporary host failures and a missing or incomplete result file
   **Then** keep the job pending with visible last observation, retry with bounded backoff and collect the matching completed result exactly once. Repeated polls and reconnects preserve the result and exit status.
3. **Refuse blind cancellation** (R1)
   **Given** an unreachable host, stale or unreadable liveness, mismatched job identity or reused process ID
   **When** an authorized cancellation is requested
   **Then** refuse without sending or queuing a cancellation, even for later replay. Require a new explicit request and fresh positive identification at the executor. A completed job keeps its result.
4. **Cancel only the identified job** (R1)
   **Given** an authorized request for a running job with fresh liveness
   **When** the executor confirms the same live job at dispatch and receives a duplicate request
   **Then** cancel once, record the outcome and refuse any dispatch if liveness becomes unknown between request and execution.
5. **Constrain execution** (R1)
   **Given** a disabled project, untrusted event text, an unauthorized caller or a target outside the configured job and path set
   **When** a launch or cancel is attempted
   **Then** no command runs. Keep host credentials outside the ledger and messages, and treat logs and results as data only.

Verify: Disconnect the orchestrator from a host double, collect one result after restart and inspect the cancel trace during an outage.

**Verified when** the fixture tests pass in CI and, after release, the verification lane records the version and a before-and-after check on a live small github.com setup with the feature off. Compare run reporting and stop messages and verify no job dispatch or host polling occurs.

## Boundaries

- This feature defaults to off. A small github.com setup works unchanged without new settings. In worker mode Plotroom sends keyed requests and records observations. The worker performs detached launch, polling and the final liveness check. A direct adapter needs a revised action allowlist and explicit authority. Neither mode adds a mandatory service, arbitrary shell tool, infrastructure action or paid trial.
- Ledger migration — yes. Persist job identity, executor binding, safe paths, observations, result receipt and action keys. No preexisting run becomes a managed job.
- Ship one feature PR with tests, a short section in docs/ and the README status update. Include a migration note and test backup and upgrade of an existing ledger.

## References

- parent — _bmad-output/initiative-a-larger-setup/tickets/epic-remote-jobs/epic-remote-jobs.md, Requirements R1
- guide — docs/tools.md, budget_open
- delivery — docs/lane-merge-notices.md

## Notes

- Decision: 2026-12-19, proposed lane order. Prepare separate host fixtures only until 95 lands. Take the shared files and run reports from that head. No evidence feature is required at runtime.

- Unknown: C1–C4, C7, C11, AD-8, AD-12, AD-14, AD-15 and AD-17. Launching or canceling a process exceeds the automatic action list in C4. C3 still forbids deployment and infrastructure operations. Have a worker own execution and report results (recommended), authorize an explicit restricted job adapter with a new action boundary, or defer. No option permits deployment, infrastructure changes or trigger-driven spending.
- Risk: high. A repeated start or blind cancel can disrupt remote work.
- Extra check: Report another project's job ID from the same host and confirm neither result collection nor cancellation crosses projects.
