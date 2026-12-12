---
title: 'A webhook-woken read of main opens and clears main_red, and a burst cannot starve it'
type: bugfix
ticket: '86'
created: '2026-12-12'
status: built
baseline_revision: '9cc0f8e068ee47bf406766a6df4c06f34539d0b6'
route: oneshot
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick, adversarial]
review_loop_iteration: 0
context: ['AGENTS.md', '_bmad-output/backlog/bug-a-webhook-woken-read-of-main-never-opens-or-clears-main-red.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Backlog 86 (#494). A completed `workflow_run` on the default branch wakes a read of main and its CI, which
returns without running the report step, so `main_red` opens and clears only at the next scheduled poll. A burst of
`check_run` deliveries can also spend the minute's 30 woken requests, and main's read is then cut off and forgotten.

**Approach:** After a woken read of main's CI, run the same report step the scheduled pass runs, once per read and
without job-log reads, and run it also when the rest of the batch is cut off. Keep a share of woken requests and starts
that only main's CI read may use, and read main's CI history before anything else a woken read of main takes. Woken
work stays under a fixed limit, and the rate floor, cooldowns and the scheduled poll's deadline stop it as before.

</frozen-after-approval>

## Implementation Notes

Oneshot: about 130 lines of code in four source files, plus tests and docs.

**Why a burst hides main today.** Main is already read first within a batch, so order inside a batch is not the
problem. `WakeQueue.take` starts a batch as soon as one request of the 30 is free and clears what it hands out. The
batch is then stopped at its first or second request, and the main hint is gone. A larger cap alone does not help: the
burst spends that too.

**The cap: a share for main's CI, on top of the 30.** The read of main's CI may use 10 requests and 2 starts a minute
beyond what other woken work may use (30 and 6). The hard limits are 40 requests and 8 starts a minute. Other work can
never use the share. Main's CI may also use what the others leave, so it seldom waits; many reads of main in one
minute can therefore leave the others less than 30, as they could before. It starts only when 10 requests are free, so
it waits at most a minute, and only when earlier reads of main's CI used the share.
- Not a share inside the 30: other woken work would fall to 20 a minute, and the trial already stops 140 woken polls
  in 6 hours at 30. Fixing main would make pull requests staler.
- Not a priority alone: it would hold every other hint back while main waits, and main would still wait up to a minute
  for room the burst had used.
- Not only a larger cap: the burst would spend that too.
- Cost: at most 10 more requests a minute, and only when main is woken. The floor still stops every woken request.

**Its own target.** A delivery about main now asks for `main_ci` (the configured workflow's history), which uses the
share, and for `main` (the head, every workflow's runs and the head's checks), which does not. The queue hands out
either without the other, so when a burst has spent the 30, main is judged at once and the rest of its read waits for
room. `main_ci` is all the item needs: two requests for the branch and its tip, one for the list, one for a newly
failed run's jobs, and one for the tip's runs when the gate waits for the tip. The `main` read costs a request for
each unfinished run, which no small share could cover. The price is that the branch and its tip are read twice.
`main_ci` is also kept when 64 targets are already waiting.

**A known limit.** When the stored CI read is incomplete, the jobs of every failed run since the last success are read
again. With seven or more such runs the read can exceed 10 requests, and after a burst it is cut off and left for the
scheduled poll. Main then already has an open item, and a passing run still clears it, because the read stops at the
first success.

**When the report runs.** Once per read of main's CI. Normally right after main's part of the batch and the checks of
the runs the delivery named, so the item names the failing tests when the checks could be read. When a head in the
batch is nobody's (main moved before its run ended), or the batch also has the repository-wide hint, the whole pass
reports: it reads that commit's checks, and it reads main's CI again only when a failed run's jobs could not be read
the first time. If the batch is stopped or rate limited after main's CI was read, the report runs on the way out.

**Flakes.** A proof recorded before the wake counts, as in a scheduled pass. Only a newer run of the workflow can
prove a failure a flake, so the newest failed run cannot be excused by the pass that reads it. One case differs: an
older commit's run ends red while a newer run has already passed the same job. Its head is then nobody's, so the whole
pass looks for the proof first; if a cap cuts that pass off, the item can open until the scheduled poll clears it. The
merge gate judges main by the same evidence meanwhile.

**When the report is cut off.** It asks GitHub nothing (`read_logs=False`), so neither the cap, the floor nor the
deadline can stop it. It therefore also runs when the rate floor is crossed mid-batch. Its writes are one transaction,
so a process that dies leaves either none of them or all. The scheduled poll reads main's CI again, and its report is
idempotent, so it finishes the job and adds logs. A read of main's CI that is cut off writes nothing and changes no
item.

**In a burst** main's CI can be stored at a newer tip than main's other evidence. The gate then refuses with "the two
reads have not caught up with each other", which is safe. It lasts until the rest of main is read: normally within a
minute, and at the latest at the scheduled poll.

**No migration.** The existing events, item kind and resources are used; the queue is in memory. Nothing under
`src/plotroom/adapters/store_sqlite` changed.

**Files.** `serve.py` tells the queue whether the project has a `ci_workflow`; without one the `main_ci` target is not
queued. `wake.py` (the limits, the share, the `main_ci` target), `webhook.py` (which targets a delivery asks for),
`details.py` (`_forced_main_ci`, and where the report runs). `tests/test_woken_main_red.py` is new; the `rig` in
`tests/test_github_rate_floor.py` takes a gate policy.

**Checked that the tests bite.** On the old source, with the new names stubbed, 13 of the 22 tests fail, the ones for
criteria 1 to 3 among them; the others guard rules that already held. Nine mutants of the fix are each caught by a
test: judging the stored tip, no share needed to start, the rest of main's read on the share, a second CI read in a
batch, reusing a CI read whose jobs are missing, a report before the whole pass, a report before the run's own checks,
a full queue that drops a hint already waiting, and a CI target without `ci_workflow`. The reviewer's scripts were run
again on the result: 400 fuzzed queues gave no refused CI read, no zero wait and a longest wait of 61 seconds.

## Review Triage Log

Two lenses: quick, and an adversarial review with its own scripts. Findings both made are one row.
- high, patch: a main hint was used up when the ordinary 30 were spent, so main's head, runs and checks waited for the
  scheduled poll; without `ci_workflow` the whole read was lost. The old code kept the hint. Fixed by the `main_ci`
  target.
- medium, patch: a batch with the repository-wide hint read main's CI twice, and a failed second read threw away the
  first. The pass now uses the batch's own read.
- medium, patch: a failed run of a commit that is no longer the tip was reported twice, first without its tests. Now
  once.
- medium, patch: at 65 waiting targets a hint already waiting was dropped, not absorbed, so a cycle could clear it
  early.
- low, patch: the other targets of a delivery into a full queue were counted as absorbed, and its ID was recorded, so
  a redelivery could not bring them back.
- low, patch: the docs promised test names an item opened during a burst can lack.
- low, documented: main's CI read can need more than 10 requests (A known limit, above). A larger share would raise
  the hard limit for a case in which main already has an open item.
- low, patch: two mutants passed the tests. Both are now caught.
- own finding, patch: an unexpected error in a batch could leave the "not reported yet" flag set for the next
  scheduled poll, which would then skip its CI read. The scheduled pass now ignores the flag.

Second pass, the same adversarial reviewer on the rework:
- medium, patch: the whole pass reused a CI read whose failed run had no job list, so no item opened. It reads again
  now.
- low, patch: the test that the rest of main's read waits passed with the defect put back. It now spends the requests
  directly.

Kody, on the first pushed head: three findings, all patched.
- medium: a former tip that still heads a pull request was reported before its checks were read.
- medium: a project without `ci_workflow` could spend starts on batches with nothing to read.
- low: the batch's heads were looked up twice. They are now looked up in one query.

## Verification

**Commands:**
- `uv run pytest tests/test_woken_main_red.py tests/test_github_webhooks.py tests/test_main_red.py tests/test_github_rate_floor.py -q` -- expected: pass
- `uv run pytest -n auto --dist worksteal -q` -- expected: pass
- `uv run ruff check src tests && uv run ruff format --check src tests && uv run pyright` -- expected: clean
