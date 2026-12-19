---
epic: epic-remote-jobs
date: 2026-12-19
verdict: rejected
criteria: declared
headless: true
---

# Durable remote jobs retrospective

## Epic summary

[Epic 105](epic-remote-jobs.md) · [#510](https://github.com/mgd43b/plotroom/issues/510) · 0.11.0 at `22c3348`

| Story | Build record | Merged PR | Plan range | Release witness |
|---|---|---|---|---|
| [105.96](tickets/story-recover-remote-job-results-after-disconnect.md) | [Plan](tickets/story-recover-remote-job-results-after-disconnect-plan.md) | [#531](https://github.com/mgd43b/plotroom/pull/531) | `e3158d4..96dc262` | [#519](https://github.com/mgd43b/plotroom/issues/519#issuecomment-7875857017) |

At intake every listed plan was `built` and every story was in `review`. No tickets were pending.
Ranges start at the recorded baseline and end at the next baseline or the inferred final merge.
Use each PR's first-parent diff to separate concurrent work. No separate run folders or session
logs were available, so this review draws no conclusions about session behavior.

## Findings

- **R1 · accept the normal disconnect and cancellation checks.** `core/remote_jobs.py`
  (554 lines) keeps worker dispatch, observations, cancellation and result polling behind
  the project writer. The worker owns execution. `RemoteJobs.poll` reads submitted results
  from the ledger. There is no host execution adapter. `test_remote_jobs.py:142–277`
  covers lost launch reports, bounded retries, missing results, stale identity, PID reuse
  and final worker checks. Revision 0038 leaves existing runs unmanaged.
- **Recovery edge · address J1 before acceptance.** With no targets, `Ledger.__init__`
  supplies no job settings. `UnitOfWork.save_lane` tests outstanding dispatches only if
  `self.jobs` exists. After an archive, `RemoteJobs._worker` refuses reports even after
  restoring the original target. A durable obligation depends on a removable setting.
  Check persisted dispatches through the whole opt-out and restore cycle.
- **Coverage gap.** `test_archive_and_config_changes_do_not_bypass_job_binding` changes
  a root, then restores the target before attempting archive. That test leaves at least one target
  configured throughout. The recovery rule in [the worker protocol](../../../../docs/tools.md#recover-remote-jobs)
  calls for reconciliation before archival.

## Behavior verification

With `test_remote_jobs.DetachedHost` and temporary SQLite transactions, a cancellation
refused during an outage stayed refused on recovery. Submitting the completed observation
twice collected one result and then zero. The worker trace contained one start.

A second probe dispatched a start, reopened the same project with no targets and successfully
archived the lane. After restoring the target, the worker's completion report failed with
`remote job requires a current lane`. The recorded dispatch had no collected result.
No process was started on a real host.

The #519 comparison reports no job tracking or polling with `[[remote_jobs]]` absent
throughout. It did not remove a target during an outstanding dispatch.

The [verification record](../write-list-2026-12-19-retrospective-candidates.md#verification-record) gives the shared fixture scope,
release comparison and limits of the live evidence.

## Previous-retro follow-through

At `22c3348`, the preceding epic (`epic-item-evidence`) had no retrospective on main.
There were no earlier action items to verify. This batch proposes all seven sets together.

## Action items

- [J1](../write-list-2026-12-19-retrospective-candidates.md#j1) — Job ledger maintainer to protect outstanding dispatches across opt-out and both archive paths before closure.
- [V2](../write-list-2026-12-19-retrospective-candidates.md#v2) — Verification lane to check disconnect and cancellation with an authorized worker after J1.

## Decision records

The story 96 plan and `0556692` put durable action keys and the final process check on the worker. This is the declared worker-only execution contract, also documented in the worker protocol. No separate decision record proposed.

## Acceptance verdict

**rejected** against the declared criteria. The specified host-double checks pass. The opt-out and archive sequence can permanently prevent collection of an already dispatched job. That loss of recoverability blocks R1 even when the original configuration returns.

## Open questions

Can both archive paths preserve outstanding work while still allowing a project with no job history to run with tracking off?

## Assumptions

The headless run used the explicit folder `-H tickets/epic-remote-jobs` under the initiative for #510.
The machine verdict is `rejected`. There was no human override.
The release witness covers compatibility with the options absent. Enabled checks used fixtures only.
Scope approval is pending for J1, V2. No decision record was written.
