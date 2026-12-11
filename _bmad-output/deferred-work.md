
- source_plan: `_bmad-output/plan-gh-450-451-459-460-runtime-and-readiness.md`
  summary: A project withdrawn by the background integrity check still accepts signed webhook deliveries and queues wakes for its stopped poller.
  evidence: The webhook receiver is built once from `Daemon.ledgers`, which still lists the withdrawn project; harmless (no ledger read), but it answers 2xx where tools answer `unavailable`.

- source_plan: `_bmad-output/backlog/bug-a-merge-webhook-leaves-the-outside-merge-audit-waiting-for-the-poll-plan.md`
  summary: Under REST 2026-03-10 every merge commit comes from the merge-record backfill, which still runs only as an optional read, so while the rate budget is under twice the floor no outside merge is judged and no lane merge notice is sent.
  evidence: `GitHubDetailPoller.poll` runs `_backfill_merge_shas` only when `optional and not forced` (`budget.optional_ok()`); before 2026-03-10 the list poll supplied the commit, so the backfill was history only. Bounded: the reads resume once the budget recovers, and a merge delivery reads the record at once (#470).
