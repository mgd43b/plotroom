---
id: 96
type: story
title: "Recover remote job results after disconnect"
parent: epic-remote-jobs
covers: [R1]
after: ["100.89", "100.90"]
refined: true
hitl: false
risk: high
tracker_id: "519"
remote: "https://github.com/mgd43b/plotroom/issues/519"
tracker_status: review
status: built
---

# Recover remote job results after disconnect

## Description

A run report records an observation. A budget stop queues a worker message. Neither launches a remote process, retrieves a result file or cancels a job. The allowed automatic actions do not include remote execution.

Track jobs launched by the worker, poll for and collect results, and guard cancellation.

## Requirements

1. **Detach exactly once** (R1)
   **Given** an explicit orchestrator request for an allowed job on a configured host alias
   **When** the worker starts a detached job on the host double and its first report is lost
   **Then** the job survives disconnect. Plotroom launches nothing. Reconcile the worker’s report by stable request identity and record job ID, host alias, log path, result-file path and state once. Uncertain launch status requires reconciliation before another start.
2. **Collect on reconnect** (R1)
   **Given** a job finishes while the orchestrator is disconnected
   **When** Plotroom resumes polling for the worker’s result after restart through temporary host failures and a missing or incomplete result file
   **Then** keep the job pending with visible last observation, retry with bounded backoff and collect the matching completed result exactly once. Repeated polls and reconnects preserve the result and exit status.
3. **Refuse blind cancellation** (R1)
   **Given** an unreachable host, stale or unreadable liveness, mismatched job identity or reused process ID
   **When** an authorized cancellation is requested
   **Then** refuse without sending or queuing a cancellation, even for later replay. Require a new explicit request and fresh positive identification by the worker. A completed job keeps its result.
4. **Cancel only the identified job** (R1)
   **Given** an authorized request for a running job with fresh liveness
   **When** the worker confirms the same live job at dispatch and receives a duplicate request
   **Then** only the worker cancels, once. Plotroom records the reported outcome. Refuse dispatch or execution if liveness becomes unknown at either step.
5. **Constrain execution** (R1)
   **Given** a disabled project, untrusted event text, an unauthorized caller or a target outside the configured job and path set
   **When** a launch or cancel is attempted
   **Then** no command runs. Keep host credentials outside the ledger and messages, and treat logs and results as data only.

Verify: Disconnect the orchestrator from a host double, collect one result after restart and inspect the cancel trace during an outage.

**Verified when** the fixture tests pass in CI and, after release, the verification lane records the version and a before-and-after check on a live small github.com setup with the feature off. Compare run reporting and stop messages and verify no job dispatch or host polling occurs.

## Boundaries

- This feature defaults to off. A small github.com setup works unchanged without new settings. Plotroom polls for the result through a read-only interface and sends only authorized, keyed worker messages. Only the worker launches or cancels a process. No direct execution adapter, mandatory service, infrastructure action or paid trial.
- Ledger migration — yes. Persist job identity, worker binding, safe paths, observations, result receipt and action keys. No preexisting run becomes a managed job.
- Ship one feature PR with tests, a short section in docs/ and the README status update. Include a migration note and test backup and upgrade of an existing ledger.

## References

- parent — _bmad-output/initiative-a-larger-setup/tickets/epic-remote-jobs/epic-remote-jobs.md, Requirements R1
- guide — docs/tools.md, budget_open
- delivery — docs/lane-merge-notices.md

## Notes

- Decision: 2026-12-19, approved lane order. Prepare separate host fixtures only until 95 lands. Take the shared files and run reports from that head. No evidence feature is required at runtime.

- Decision: On 2026-12-19, the coordinator asked “Approve the list with all six recommended options?” Matt answered “Yes, all recommended”. The worker owns execution and reports to Plotroom. Plotroom records job identity, polls for and collects results, and guards cancellation. It launches nothing (C1–C4, C7, C11, AD-8, AD-12, AD-14, AD-15, AD-17).
- Risk: high. A repeated start or blind cancel can disrupt remote work.
- Extra check: Report another project's job ID from the same host and confirm neither result collection nor cancellation crosses projects.
