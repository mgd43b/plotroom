# What Plotroom does

The main tools, grouped by the job they do. Back to the [README](../README.md).

**Coordinate the work.** The orchestrator gives each worker a lane (a branch and its work items)
with `lane_start`. A worker may hold several lanes when no branch could match two of them, and
`lane_archive` ends one. For obsolete work on a merged lane, the orchestrator can use
[`lane_archive_preview` and `lane_archive_settle`](#settle-obsolete-steps).
By default, a lane holds its work items until it is archived, or until it is finished:
its PR has merged and its checklist (even an empty one) has no open steps. A finished lane's items
can go to a new lane, while the finished lane stays on the board, with its archive proposal, until
it is archived; until then the `idle_worker` item still counts them as assigned. A lane whose PR
merged without a checklist keeps its items until it is archived. `lane_start` asking for an item a
lane still holds is refused, and the refusal names each such item and the lane holding it; `#42` and
`owner/repository#42` name the same issue of the project. When its worker is shared or holds several lanes, a session acts only on
the lane its git branch binds it to
([one worker token for many lane sessions](running.md#share-one-worker-token-between-lane-sessions)).
Workers `claim` the paths they plan to change, with a reason. Projects can opt in to
[quiet claim review](#review-quiet-claims). Overlapping
claims, and PRs that touch another lane's claims, become items for the orchestrator before the
work collides. A PR item whose file list was read before the PR last changed (a retarget can
change the diff and keep the head) stays open with an `unconfirmed` note until the list for the
PR's latest revision is read. `next` pages through one ranked attention queue for your role: overlaps, lanes
waiting on the orchestrator, PRs ready to merge, stale questions and missing action routes. With
`kind`, such as `next(kind="flake_candidate")`, it pages through the open items of that kind only;
a kind it does not know is refused with the list of item kinds. The item kinds are `archive_lane`,
`ask_buried`, `ask_optionless`, `ask_orphaned`, `ask_stale`, `branch_update_conflict`,
`branch_update_reconciliation`, `budget`, `checklist_dropped`, `checklist_reminder`, `claim_overlap`,
`claim_release_proposal`, `clerk_import_bind_trigger`, `clerk_import_review_pull`, `clerk_import_skipped_pull`,
`duplicate_lane_pr`, `failed_action`, `flake_candidate`, `idle_worker`, `inbound_message`,
`lane_merge_unrouted`, `lane_merged`, `lane_waiting`, `main_red`, `main_unverified`,
`merge_ready`, `merge_refusal`, `outside_gate_merge`, `pr_claim_overlap`, `remerge_now`, `route_missing`,
`textual_conflict`,
`ticket_tree_move`, `train_failure_review`, `trigger_notification` and `watcher_not_running`.
[Pickup tracking](#track-urgent-pickup) adds `missed_pickup` and `worker_stopped`.
`wait` blocks until something you can see changes. `snapshot` summarizes the board or reads one lane in full,
so a fresh chat picks up where the last one stopped.
*Also: `lane_update`, `release`, `claims`, `overlaps`, `ack`, `ack_kind` (orchestrator only,
acknowledges every open item of one kind and returns the count and the IDs in `items`),
`lane_branch` (orchestrator only, sets a branch that matches the lane's `branch_pattern`),
`lane_archive`.*

**Merge safely.** `merge_gate(pr)` returns `MERGE` or `REFUSE` for the exact PR head, with its
reasons and how old its evidence is. It checks the PR's checks, review threads, main's CI, base
freshness, overlaps and closing keywords, and can require a completed Kodus review. The verdict
is advisory: a person or a clerk session does the merge. A refusal someone can act on goes to
the owning worker, or to the orchestrator for a PR no lane owns. During a deploy window,
`freeze` makes `merge_gate` refuse every PR until `unfreeze`. Like every verdict, that is
advice: it does not stop anyone from merging outside the gate. A fixture branch update that a
freeze stops before it is sent goes out after `unfreeze`.

With [textual conflict advice](features.md#textual-conflict-advice) enabled, `merge_gate(pr)`
adds `textual_conflicts` with `total`, `offset` and up to ten `comparisons`, conflicts first.
Use `conflict_offset=10` for the next page. Each result is `clean`, `conflict` or `unknown`.
A queued collision names the candidate SHA and its ordered `members`. These predictions do
not change the verdict. The comparison with the default branch is separate from rule 4.

`lane_start` includes known `textual_conflicts` for a matching lane. Later collisions appear in
`next(kind="textual_conflict")` with a summary per lane and one for PRs without a lane. Each
summary lists all affected `prs`, the `total` conflict count and up to ten comparisons. A new
pair wakes a snoozed summary even if the preview stays the same. The clerk or orchestrator can
page through the remaining conflicts with `merge_gate` for each affected PR.

When a colliding PR lands, `next(kind="remerge_now")` names the updated default branch, its tip
and the landing SHA. Each waiting PR gets one item per landing SHA, even when several PRs land
together. A new tip hides the item until Plotroom verifies the landing again, then the same item
shows the current tip. Acknowledged items stay closed. Closing a PR without merging gives no prompt.

*How old a verdict's evidence is:* `as_of` is the oldest observation among the verdict's inputs.
It is not the age of all of them, and an input is counted whether or not a rule got to it: a
verdict refused by an early rule still counts the later rules' inputs. `as_of_input` names the
input `as_of` comes from, `inputs` lists each input's `name` and its own observation time
(`as_of`), oldest first, and `as_of_is` says the same in words. The names are, in the order that
settles a tie:

- `pull_request`: the pull request's own row. It is rewritten only when the pull request changes
  or a full walk of the list reaches it (one polling cycle in 60), so it is often the oldest by
  far while everything else is fresh.
- `pull_list_poll`: the last poll of the pull request list, which confirms that row is current.
- `checks`: the head's check runs.
- `commit_statuses`: the head's commit statuses.
- `review_threads`: the PR's review threads.
- `main_ci`: the CI runs of the default branch.
- `labels`: the PR's labels.
- `main`: the default branch itself.
- `comparison`: the comparison of the PR with the default branch.
- `pull_text`: the PR's body and commit messages, every commit included. Past the 250 commits
  GitHub lists for a PR, they are read from a comparison of the PR's base with its head.
- `kodus_review`: the Kodus review evidence, only where a Kodus review is required.

An input that has not been observed is left out. A `merge_gate` call without `expected_head_sha` or
`expected_main_sha` answers from stored evidence without rechecking GitHub. A call with either SHA
tries to recheck GitHub when the stored evidence gives `MERGE` or the only refusal is an expired
main CI read. A rate-limit cooldown can prevent the recheck. A verdict judged on a live read has
inputs with the read's time and no `pull_list_poll`. A verdict that refuses on what the store holds
because something changed during the read lists the stored inputs. The recorded verdict event
keeps these fields as they were when the verdict was first reached.

*From a script:* `plotroom gate PR --head SHA` reads the same verdict once, pinned to that head
(as `expected_head_sha`; `--main SHA` adds `expected_main_sha`), prints it as JSON and exits. It
acts on nothing and never starts a daemon: it uses the running local daemon and a locally stored
clerk or orchestrator token (`--token-id`, or `PLOTROOM_TOKEN_ID`). `--url` names a
[hosted daemon](running.md#use-a-hosted-daemon) instead, with `--token-id` or `PLOTROOM_TOKEN`. Its
exit status:

| Status | Meaning |
| --- | --- |
| 0 | the verdict is `MERGE` |
| 3 | the verdict is `REFUSE`; the JSON gives the reasons and their `exit_class` |
| 1 | the call failed: no daemon, no usable config or local token, a refused token (a worker's, say), an invalid PR, or an answer with no verdict. When the daemon answered, stdout holds its `{"ok": false, "error": {...}}` |
| 2 | a usage error, such as a missing `--head` |

On 0 and 3, stdout holds the verdict itself, as the `merge_gate` tool returns it.

A merge script that decides on its own can print whether the gate agrees:

```bash
pr=42
head=$(gh pr view "$pr" --json headRefOid --jq .headRefOid)
verdict=$(plotroom gate "$pr" --head "$head" --token-id "$CLERK_TOKEN_ID")
case $? in
  0) echo "gate agrees: MERGE" ;;
  3) echo "gate says REFUSE: $(jq -r '[.reasons[].code] | join(", ")' <<<"$verdict")" ;;
  *) echo "gate unavailable" ;;
esac
```

*New in 0.1.2:* `prs` lists the project's PRs with their merge state, who
merged them and whether auto-merge was armed. When main goes red, a `main_red` item names the
failing jobs. A job with a kept log gives a three-line excerpt unless its annotations all name
tests. The excerpt starts at the first error line before Actions' cleanup. For a pytest step
that is the first `E` line of its failures or errors, or else the first failed test its summary
lists; for node:test (spec or TAP reporter) the first failed test in its "failing tests" section,
or its first `not ok` block's error; for Playwright (list, line or dot reporter) the first numbered
failure block (`1) [project] › file:line:col › title`), or, when the log starts part way through
the blocks, the first spec the list reporter marked `✘`. For any other step it is the first
error-looking line that does not report a passing test, or the step's last lines when it names no
error. A passing test's line (pytest `PASSED`, go `--- PASS`, node:test `✔` or `ok N`, Playwright
`✓` or `[n/m]`) is never an error line, whatever its test name says. GitHub's own annotation
for a failed step, which says only "Process completed with exit code 1.", is not used as a
test or an excerpt, and neither is any other annotation of the workflow itself.
The item opens and clears on the scheduled poll, and sooner when a
[GitHub webhook](features.md#wake-polling-from-github-webhooks) wakes a read of main. An item a
webhook opened has `log_kept: false` and no log excerpt until the next scheduled poll reads the logs.

*Which annotations are tests:* a failure annotation lists a test only when its title is a test id
(it holds `::`, ` > ` or ` › `, as pytest and JUnit ids and vitest and jest full names do), or the
job's log shows a failing test in the same file with that name. A title nothing confirms, such as a
linter's `ruff (F401)` or a bare test name, is given as `annotations`, with its title, and never as
a test. The log excerpt and the tests parsed from the log are then shown too; only a job whose
annotations are all tests leaves them out. The shape rule is a heuristic: a lint rule whose name
holds one of those separators (`clippy::needless_return`) reads as a test. The flake rules classify
with the same function, and also accept a JUnit report or a passing-test notice that names the same
path and title ([flake candidates](features.md#flake-candidates-and-ci-policy-jobs)).
When every listed job's log shows when it failed, the item names a `root_cause`: the job that
failed first, with its failing step and test ids. The job and root cause take `failing_step` from
the first named step with conclusion `failure` in the GitHub Actions jobs response. If the response
has no named failed step, the field uses the job log's group header when available. The log still
supplies the failure location, excerpt, and any tests parsed from its output. If long step names
would push the item over the page's token budget, the page tries shortening them to 60 characters
with an ellipsis so it can keep the job details. Use `next(item=...)` with the item's ID to read
the full names.
`ci_log(job)` pages through the job's kept log. Pass `at="failure"` to start at the first error
line or `at="step"` to start at the group header the log associates with that failure. Every page
also gives `step_offset` and `failure_offset` to page from there.

*Canceled runs of main:* a canceled run of main's tip with a failed job that is not a proven flake
opens a `main_red` item, as a failed run does; canceled runs of older commits do not. When the
tip's run was canceled with no such job and nothing else judged the tip, a `main_unverified` item
names the run to rerun, and main is not reported green from an older commit
([how main is judged](features.md#local-merge-readiness)).

*How much of a job log is kept:* at most 256 KiB, read from one download. A log that fits is kept
whole. A longer one keeps its last lines and, when the failing step's first failure-looking line
(a test runner's own mark of a failed test, else the first line with an error word that does not
report a passing test) is further back than that, also the step's opening line and about 64 KiB of
the log from that line, with the tail shortened to fit. The failing step is the last one to
report an error before Actions' post-job cleanup or, when none did, the last post step after it to
report one. Where lines were left out between kept parts, the log says so with a line such as
`##[plotroom]lines 9-118 of the job log are not kept`, which gives the full log's own line numbers
(counting lines that end in a newline). A log kept from its tail alone has no such line, whether
the failure is in the tail or no failing step was found: only `truncated` and `bytes` show that
its head is gone. The failing
step's own `##[error]` line is kept with it so the log can still place the failure. `total_lines`,
`step_offset`, `failure_offset` and every other offset count the lines that were kept, so a
page that starts at `failure_offset` shows the first failure and the
lines after it; `truncated` is true and `bytes` is the full log's size whenever anything was
left out.

*How long a job log is kept:* for as long as its job can still be looked at, and 24 hours more. A
log stays while its job is on the current head of an open pull request, whoever owns it, or
belongs to a `main_red` item that has not cleared, acknowledged or not. Once neither holds (the
head moved, the PR closed or merged, or the item cleared), the log is deleted after a grace period
of 24 hours; if it becomes reachable again first, the 24 hours start over the next time. Until it
is deleted, `ci_log` still returns it to the callers its access rules allow: the clerk and
orchestrator, and no longer a worker whose PR has moved on. The sweep that deletes logs runs once
in every polling cycle, one cut short by a rate-limit cooldown or a failed read included. It costs
no GitHub request and looks at 50 logs at a time. A round goes through the logs there were when it
began, so with many kept logs one is deleted some cycles after its 24 hours are over. The 24 hours
are counted from the first sweep that finds the log unreachable, including for logs kept before
this rule, or from GitHub's latest change to a pull request still at the log's head, so that one
reopened and closed again between two looks starts them over. A head pushed away and back again
between two looks can pass unseen. The store reuses the space a deleted log frees, so it and
its backups stop growing with old logs; the files do not shrink.

*What a worker may read of CI:* a worker token fixes its own PR's CI without a clerk token's write
tools. `pr_ci(pr)` gives a PR's check runs at its current head: each check's name, status and
conclusion, how fresh that evidence is (`as_of`) and whether it is complete. A failed Actions job
also gives its `job` id and `log_kept`, and `ci_log(job)` pages through that log as it does for
red main. Checks the merge gate ignores (`ignore_checks`) are marked `ignored` and get no log, and
commit statuses are not listed. A worker owns a PR when its lane does, by the rule the merge gate
uses (the lane's branch or branch pattern, else the PR number the lane named), or when the PR is
on a branch no lane has and one of its changed paths matches a glob the worker's lane claims. A
PR another lane owns, a PR from a fork, a branch two lanes match, and a PR whose file list is not
recorded for its current head and revision are not owned by claim. A session bound to a lane by its
git branch owns a PR only when that lane does; one scoped to no lane reads none. Only the first ten failed jobs of an open PR
are listed and kept, and a job of one of main's own CI runs is never a worker's. Plotroom keeps a failed job's log for an
open PR only when some worker owns it, within the same limits as red main's (at most 256 KiB from one download, the tail
plus a window from the first failure, the same not-kept markers), so a PR no worker owns costs no
GitHub request. When the current head's checks link a job to an open PR the session owns,
`ci_log` explains if the check is ignored, the job finished without failing, or the job
was excluded from log retention. If the job's completion or log is still pending in
Plotroom, the response says to try again after the next GitHub read. Jobs that
Plotroom cannot link to an owned PR receive the same ownership refusal as jobs on another
lane's PR or on red main, regardless of whether the job ID exists.
Workers cannot read `prs` or `merge_gate`. The clerk and orchestrator read `pr_ci` for any PR and
`ci_log` for any kept log.

**Keep promises.** `lane_ready` attaches a post-merge checklist to a PR and its head. It accepts a
head the poll has not seen yet when a fresh read of GitHub confirms it. While the checklist is
pending, a new head that only merges the default branch into the old one (an update-behind merge)
keeps it; any other head change drops it and gives the orchestrator a `checklist_dropped` item with
the steps ([post-merge checklists](features.md#post-merge-checklists)). After the checklist's
head merges, record completed work with `checklist_done`, which
confirms a merge the poll has not seen yet with a fresh read of GitHub. A `trigger`
fires once or every time a condition comes true, such as a PR merging, main going green with its
images built, or a checklist emptying. It can message a worker, notify the orchestrator, mark a
lane or propose archiving it.
*New in 0.1.2:* when a lane's PR merges, its worker is told once, in its
own channel ([lane merge notices](lane-merge-notices.md)).

Plotroom publishes `checklist_reminder` items every 24 hours by lane and owner. An open item's
step list reflects the latest tick. These list updates are silent.
Configured workers receive their own items, and the orchestrator receives items for unmapped
owners. `ack` snoozes a reminder until at least 24 hours after publication. The orchestrator can
call `checklist_move(lane, destination, request_id, step_id=...)` with a native step ID or use
`step` for exact text. The destination lane's named snapshot lists the resulting
`follow_up_steps`. Use `checklist_done(lane, request_id, follow_up_id=...)` to complete one.
Open follow-up steps block `lane_archive` and are eligible for reminders 24 hours after the move.
For obsolete work, see [Settle obsolete steps](#settle-obsolete-steps).

**Keep your word, exactly.** `decide` records a decision word for word, with where you said it
and the tickets it governs, and `decisions` lists them. `ask` tracks a question tied to a GitHub
issue comment and flags it when it goes stale. `goal_set` saves a rule such as "every open issue
in milestone 1 has an owner", and `goal` checks it against GitHub's issues and lists what is
missing.

**And the rest.**
- `brief` drafts a worker's handoff from the ticket's full text and the paths other lanes have
  claimed.
- `search` covers messages, turn reports, flake candidates as they opened, issue comments, PR
  bodies, and, for the orchestrator and observer, decisions and asks. It uses full-text search by default, and
  search by meaning when you configure an embedding endpoint. Use `next` with `kind` to find open
  items. For acknowledgment history, call
  `search(item_kind="flake_candidate", since="2026-12-01T00:00:00Z", before="2026-12-02T00:00:00Z")`
  with optional time bounds. The range includes `since` and excludes `before`. Each hit shows the
  item's latest acknowledgment in that range, even if it was snoozed or later reopened. Items
  retired by the daemon only appear if someone acknowledged them in the range. To page through
  the results, pass the returned `next_offset` as `offset` with the same search arguments. Use that
  same history search to recover IDs from acknowledgments made before `ack_kind` returned IDs. Text search
  `kinds` are `switchboard.message`, `claude.session_message`, `claude.turn_report`,
  `core.flake_candidate` (the event recorded when a flake candidate opens; the open item's kind is
  `flake_candidate`), `github.issue_comment`, `github.pr_body`, and, for the orchestrator and
  observer, `decision` and `ask`. A kind that is none of these is refused with the kinds the caller's role
  may search; another role asking for `decision` or `ask` gets no hits.
- `budget_open` records a run's spend cap. With a usage meter (OpenRouter is the first), Plotroom
  raises items at 50%, 80% and 100%, and queues a stop request for the lane at 100%.
- *New in 0.1.2:* the GitHub token can be a 1Password reference
  ([`token_ref`](secret-manager-reference.md)), so it sits in neither the environment nor a
  file.

Every token is bound to one project and one role: `orchestrator`, `observer`, `clerk`,
`worker:<name>`, `drain` or `bridge`. Every role sees every tool. Each call is checked against
the caller's role, and anything not allowed is refused with `forbidden`. The observer can call
`snapshot`, `next`, `wait`, `search`, `claims`, `overlaps`, `prs`, `pr_ci`, `ci_log`,
`merge_gate` without SHA pins, `budget_status`, `decisions`, `asks`, `goal`, and `triggers`.

## Page through decisions and asks

With `decision_log` configured, `decisions` and `asks` return up to 50 records by default.
Without it, calls that omit paging arguments keep the original complete lists and ordering.
In either setup, set `limit` to an integer from 1 through 50 to request a page. Pages
interleave copies and references by ascending creation time, then by local ID.
When a reply includes `next_after`, pass it unchanged as `after` with the same tool and
filter. The cursor advances past the last examined pair, even across timestamp ties.
Stop when the reply omits `next_after`.

`decisions(governs="owner/repo#42", limit=10)` returns only full decisions governing that
exact ticket. `asks(stale_only=true)` includes open and snoozed stale reminders and excludes
settled asks. A filtered page examines at most 50 candidates, so a sparse filter can
return an empty page with a continuation. Each call reads current records. Start again
from the first page to pick up changes behind the cursor.

Without `decision_log`, each tick still checks all pending GitHub copies. With it enabled,
each tick checks up to 50 pending copies per repository and up to 50 pending references.
GitHub projection updates and copy writes can also
advance the copy checks. A new reference gets checked immediately. Each round stops at
the highest pending ID it started with, then wraps on the next pass. Progress commits
with the reminders and survives restarts. For a steady backlog of 125 pending asks of one
kind, a newly due reminder can take up to three passes to appear. New arrivals beyond
the round's last ID join the next round. The GitHub projection still covers every pending issue.

## Link an external decision log

Full copies are the default. To let the orchestrator record a pointer instead, set one
pattern in the project table and restart Plotroom.

```toml
[projects.demo]
decision_log = "https://example.org/decisions/{entry_id}"
```

A file path such as `decisions/{entry_id}.md` works too. Use one literal `{entry_id}` in
the path or HTTPS fragment. Plotroom substitutes the ID and stores the resulting location.
It never opens the file or fetches the URL. Use a fixed host and omit credentials, query
strings, percent escapes, backslashes and parent directory segments. IDs start with an ASCII
letter or digit and allow letters, digits, dots, underscores and hyphens, up to 128 characters.

```text
decide(reference={"entry_id": "D-42"}, request_id="log-decision-42")
ask(reference={"entry_id": "Q-7", "posted_at": "2026-12-19T12:00:00Z", "option_count": 2},
    request_id="log-ask-7")
```

Send only `reference` and `request_id`. Use a new request ID for a new entry. Retries and
the `decisions` and `asks` lists retain the original locator even after a pattern change.
A row with `mode="reference"` and `verified=false` records who saved the pointer and when.
It cannot establish approval, govern a ticket, satisfy a decision goal or settle an ask.
A full-copy decision can settle a referenced ask using its `ask_id`.

For asks, `posted_at` (RFC 3339 with a time zone) and `option_count` (a nonnegative integer)
are optional. Plotroom reports omitted fields in `missing`. It flags stale asks only with a
posting time and optionless asks only with a zero count. Without a comment, `ask_buried` and
`ask_orphaned` are unavailable. Removing the setting disables new references and pauses their
age checks. Existing records remain readable.

**Ledger upgrade.** On startup Plotroom backs up an existing ledger before upgrading it.
Revision `0039` adds the empty reference table. Revision `0040` adds only indexes for history
pages and pending copies. Existing copies, citations, references and pending asks stay in
place. No setting is required to keep using full copies.

## Track work-item evidence

With [evidence enabled](features.md#work-item-evidence), use the configured read-only
ticket tree or GitHub Issues source. Use a fresh `request_id` for each write and reuse
it only to retry that call.

1. The orchestrator calls `evidence_sync(request_id, work_item)` to read the ticket.
   A ticket without a declaration stays untracked. Removing a synced declaration or
   changing it without a version increase leaves the prior set intact and returns an error.
2. A source lane calls `evidence_release(request_id, project, lane, environment, release,
   succeeded)`. Only a successful advance in the configured order unlocks requests.
   Append new labels to the order before reporting them. Unknown labels, including arbitrary
   SHAs, have no order. Changing the source or order rechecks eligibility at startup.
   Keep earlier labels in the order so corrections remain comparable.
3. The routed worker reads `next(kind="evidence_request")` and reports
   `evidence_receipt(request_id, project, lane, work_item, version, kind, environment,
   sequence, passed, reference, release?, reason?)`. Use a positive sequence increasing
   per item version, kind and environment. Give a reference to the proof and a reason on
   failure. Omit release for local checks. Otherwise report an observed successful release
   at or above the minimum and at least as recent as the preceding receipt.
4. The orchestrator reads `evidence_status(work_item)` for the last synced version, owners
   and receipts. The item stays in `needs_evidence` until all checks pass. A failure takes
   precedence, sets `gap` and returns an `evidence_gap` with the reason and reference to
   the assigned lane, or to the orchestrator if the assignment is unclear. A newer
   corrected receipt clears that gap.

Routes seed once. Use `route` to change an owner. The new lane must supply its own proof.
The request includes the preceding sequence when available. An eligible check without an active owner
raises `evidence_route_missing` for the orchestrator. Acknowledging a request snoozes it.
Only a receipt supplies proof. Ordinary run and deployment reports remain independent.

## Track urgent pickup

Add this optional table to one project. The deadline is required. The retry settings shown
are the defaults. Omit `heartbeat_seconds` to skip automatic gap detection.

```toml
[projects.example.pickup]
deadline_seconds = 300
retries = 2
retry_seconds = 60
heartbeat_seconds = 900
```

1. The orchestrator calls `urgent_send(lane, text, request_id, item)`. Omit `item` to address
   the lane's whole assignment. Save the returned `message` ID, `lane` and UTC `deadline`.
   Use the same request ID and arguments to recover a lost response.
2. The addressed worker calls `pickup(lane, message, request_id)` before the deadline. Only
   that worker's authenticated role can confirm. A shared session also needs an unambiguous
   [lane binding](running.md#share-one-worker-token-between-lane-sessions). Checkout information
   only narrows the role's access. Relay receipts, `outbox_done` and `ack` never confirm pickup.
3. Check `next(kind="missed_pickup")` on the first tick at or after the deadline, even if
   delivery is pending. Pickup at or after the deadline records the same miss immediately,
   updates the original item and cancels queued retries. Acknowledging the item keeps it
   handled. Review the reassignment proposal against the current owner before acting.
   Plotroom never moves work or releases claims on timeout.

Delivery uses the [existing routes](lane-merge-notices.md#urgent-delivery). After the initial
attempt, retries begin at the deadline and follow the configured interval on ticks. Set
`retries` from 0 to 100. Active leases can delay delivery. The receiving session must
deduplicate the action key. Work already handed to a sender cannot be recalled.

With a heartbeat window, each open lane with work items gets a watch. The worker reports
`lane_update(lane, waiting_on, request_id, item)` for an assigned item. This works without
quiet claim review. An overdue heartbeat raises `worker_stopped` even while a watcher is
waiting. A fresh heartbeat clears a gap. The owner or orchestrator can call
`worker_status(lane, status, request_id)` with `crash` or `safety_stop` for an immediate
alert, and `recovered` to end that episode. A safety stop suspends urgent delivery.
Plotroom never restarts the job.

**Migration.** Startup backs up a ledger at 0035 before applying 0036. The new tables
store urgent pickup state and monitor baselines. Earlier sends keep their original behavior
and have no deadline. Leave the table out to keep ordinary sends and watchers unchanged.

## Gate a stacked train

With [train tracking](features.md#stacked-trains) enabled, only a clerk or orchestrator can
submit candidates, attest test results and request verdicts. Use the same `train` object for
all three operations. Supply full lowercase commit SHAs and distinct PR numbers in test order.

```json
{
  "base_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "candidate_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "members": [
    {"pr": 7, "head_sha": "cccccccccccccccccccccccccccccccccccccccc"},
    {"pr": 9, "head_sha": "dddddddddddddddddddddddddddddddddddddddd"}
  ]
}
```

1. Call `train_submit(train)` on the default tip. To stack on another candidate, set
   `predecessor` and `base_sha` to that candidate's SHA. The candidate SHA identifies the
   submission. A member loses its individual merge command even while pending or stale.
2. After verifying the external test evidence, call `train_result(train, result_id, passed)`.
   Reuse a project-wide result ID only for the identical report. A worker report or a
   trigger cannot attest a pass.
3. Call `train_gate(train)` immediately before landing. A `MERGE` verdict carries both
   `pins.base_sha` and `pins.candidate_sha`. Every member must pass the fixed rules. A
   marked fix requires the orchestrator. A child waits for its parent's observed landing
   and its own tested base to become the default tip. The executor must atomically check
   both pins and the ordered candidate at landing. Stop if that guarantee is unavailable.
4. For a failure supply `passed=false` and the known `failed_pr`. Plotroom sends a keyed hold
   to the owning lane and returns the other open members and descendants to the queue.
   A delayed hold goes out only if the original lane still owns the open PR at the failed
   head and is the worker's only active lane. A shared worker token, a changed or ambiguous
   destination, a different relay board, competing ready claims, or missing ownership evidence raises
   `train_failure_review`. The orchestrator must verify the failed PR and candidate, then
   route the hold to the correct session. Plotroom does not retry a referred hold.
   Use `train_status(offset=0)` for up to 32 active candidate SHAs and 32 waiting PRs per
   page. Follow `next_offset` and submit fresh candidates for another attempt.
   Use `train_status(candidate_sha=...)` to recover one train's ordered pins and result.

## Review quiet claims

Set `claim_quiet_seconds = 86400` under `[projects.demo.github]` for a one-day window.
Omit the setting to keep the existing assignment rules and skip branch checks and proposals.

1. Map a path with `claim(lane="api", globs=["src/**"], reason="API work", item="#42", request_id="a")`.
   The branch defaults to the lane branch. Supply `branch` to select another exact branch
   owned by the lane. Repeat with a new request ID to add an item to a shared path.
2. The owning worker can send `lane_update(lane="api", waiting_on=null, item="#42",
   unpushed=true, request_id="b")`. Only that worker can clear the veto with an explicit
   `unpushed=false` and a new request ID. A heartbeat without the flag preserves it.
   Removing the window stops proposals and leaves existing vetoes in force.
   Worker heartbeats and `ingest(kind="claude.session_message", …)` accept a structured
   `item` even without a window. Message text never establishes activity.
3. Check `next(kind="claim_release_proposal")`. A signed push can wake a check. Interval
   polls also read mapped branch tips and open PRs under the project's GitHub budget.
   A changed tip, an open PR or a worker report protects work. A gap longer than two poll
   intervals or one tick, whichever is longer, requires a new baseline. Missing or
   ambiguous evidence keeps the claim held.
4. Review the whole group of linked paths and items. Only the owning worker or orchestrator
   can confirm with `release(lane="api", globs=["src/**"], proposal="item_123", request_id="c")`,
   using the proposal ID and all its globs. Plotroom rechecks GitHub and local evidence and records
   the actor, time, window and observations in the release receipt. Claims never expire.
   Without `proposal`, release removes paths only. Unfinished assignments still block pickup.

With the window enabled, idle suggestions and `lane_start` check the same assignment and
path holds, including issue aliases. Confirmation frees the listed assignments and paths
together. It leaves the lane, checklist and tickets in place.

**Migration.** Ledger revision `0034` follows `0033`. The normal upgrade backs up the existing
ledger and adds claim links, item reports and branch observations. Existing paths remain
unmapped. Reissue `claim` with an item and a fresh request ID for each path before reviewing
that lane for quiet release.

## Settle obsolete steps

Use `checklist_done` for work someone performed and `lane_archive` when no steps remain.
If the remaining work has become obsolete, only the orchestrator can preview and settle it.
Both tools use the project ledger without contacting GitHub. The lane must have a confirmed
merge, at least one open step and no open PR, including a newer PR on the same branch.
An active checklist confirms its merge. For a lane with only moved-in steps and no current
checklist, the ledger must show the merged PR on this lane and an earlier opening, reopening
or matching `lane_ready` for that PR on the same lane. A branch name alone cannot establish
ownership. An unresolved `checklist_dropped` item blocks settlement.

Call `lane_archive_preview(lanes=["release", "docs"])` to inspect 1 to 200 lane IDs without
writing anything. The limit bounds time on the ledger writer. Duplicate IDs count toward the
limit and are checked once. Results follow input order, including repeats. Each entry in
`lanes` contains the lane ID and either an `error` or its
open `steps`. Preview does not reserve the list. Settlement includes any new steps added
before the write. For example, if step 2 has supporting evidence, use

```text
lane_archive_settle(
    lane="release",
    reason="The replacement release retired this rollout",
    request_id="retire-release-42",
    evidence={"2": "release-notes/42"}
)
```

This rechecks the lane and settles **all** its open steps in one transaction. The reason
must be nonblank. Evidence is optional for any step. Key each entry by the `step_id` as a
string or the exact `follow_up_id` from preview. A blank value or a key for a closed or
unknown step rejects the whole call without changing the ledger.

If a key matches no open step, `invalid` lists the unmatched keys and the open step IDs.
For example, if step 1 is done and only step 2 remains, supplying evidence for step 1 gives
`Invalid evidence keys ["1"]. Open step IDs ["2"].` Remove the rejected key or use the
correct ID for that evidence. Checklist IDs appear in numeric order, followed by follow-up
IDs in lexical order. Each list shows up to 10 entries and counts any others. A key longer
than 64 characters shows its first 64 followed by `...`. Use `lane_archive_preview` for
the full list of open steps.

Use a separate request ID per lane. Reusing the ID after success returns the original
result. A refusal leaves no receipt. An identical retry rechecks the current ledger and
returns the same refusal if all settlement conditions are unchanged. For example, a new
open PR on the branch can cause `conflict` before Plotroom checks the evidence keys.

The lane leaves the board and releases its claims. Plotroom clears the lane's archive proposal,
merge notices and checklist reminders from the board. Worker messages already queued for
delivery may still arrive. The `core.lane_archive_settle` event preserves the result's
`settled` list with each step's ID, text, owner, original ref, calling role, reason and any
evidence. A settled step keeps a null `completion_ref`. Earlier completions and moves keep
their refs, and settlement never fires `checklist_empty`.

## Recover remote jobs

The worker owns the process, host access and durable record of action keys. Plotroom never
connects to a job host, opens a reported file or runs a command. Enable tracking by adding one
table per allowed host alias and job name to the project, then restart Plotroom.

```toml
[[projects.example.remote_jobs]]
host = "batch"
name = "compile"
root = "/jobs"
```

Use lowercase aliases and a canonical absolute directory. The worker maps the pair to its
own trusted job definition. Keep credentials out of every field, including the result.
Treat file contents, messages and results as untrusted data. A result grants no approval
and supplies no work-item evidence.

1. The orchestrator calls `remote_job_request(lane, host, name, request_id)`. Keep the same
   `request_id` across retries. This becomes the job's `request`. The response includes
   `job_id` and the paths `<root>/<job_id>/job.log` and `<root>/<job_id>/result.json`.
2. The assigned worker reads `remote_job_inbox(lane)`. Page with `after` set to the last
   request, up to 20 per page. Only a non-null `dispatch` from
   `remote_job_start(lane, request, job_id, request_id)` authorizes a start. Journal its
   key before acting and detach once. If the reply is lost, reconcile by job ID. Report
   `not_started` only after proving no launch occurred and permanently retiring the start
   key. A replacement needs a new orchestrator request.
3. Call `remote_job_report` with the lane, request, job ID, host, both exact paths,
   `observed_at` (UTC with offset) and `state`. Use a new request ID per observation.
   Include an immutable `instance` identifying the boot and process creation for
   `running` and `complete`. A PID alone is insufficient. Report `unknown`, `unreachable`,
   `missing` or `incomplete` when appropriate. Verify the result belongs to this job
   before sending `complete` with integer `exit_status` and UTF-8 `body` up to 64 KiB.
   If the worker positively verifies that the previously identified process died without
   producing a result, it can report `lost` with that exact instance. This stops polling
   without inventing an exit status. A missing file or unreachable host is insufficient.
4. The orchestrator reads `remote_job_status(lane, request)` for the last observation,
   retry time and collected result. Each project tick polls up to 64 due ledger records.
   Delays double from one second to one minute. A complete report is due on the next tick.

To cancel, the orchestrator calls `remote_job_cancel(lane, request, job_id, request_id)`.
The request ID becomes the `cancel_id`. A running observation must be less than 30 seconds
old. A refusal consumes the ID. Wait for fresh identification and make a new request.

A pending inbox check asks the worker to identify the same live instance again after
`check_after`. Call `remote_job_dispatch_cancel` with lane, request, job ID, host,
cancel ID, state, observation time, instance and a new request ID. Report an unreadable
check as `unknown`. Only a non-null dispatch permits cancellation. Journal the key once,
check the deadline and verify the same live instance immediately before signaling.
If anything changed, refuse. Report `canceled` or `refused` with
`remote_job_outcome(lane, request, cancel_id, key, outcome, request_id)`. On a lost
response, reconcile `reconcile_cancel` against the journal without signaling again.
The journal keys are `start:<job_id>` and `cancel:<job_id>:<cancel_id>`. Knowing a key
alone never authorizes execution. Pass `cancel_id` to `remote_job_status` for the current
outcome. Reconcile dispatched jobs and cancellation outcomes before archiving the lane.
The orchestrator can still read completed results after archival.

Removing the last target disables job tools and polling. Both `lane_archive` and
`lane_archive_settle` still refuse while a dispatched start or cancellation needs
reconciliation, even if the job finished before the cancellation outcome arrived.
Restore the original host alias, job name and root in the same project and restart
Plotroom. A different root cannot receive the report. Have the assigned worker check
its inbox and journal, then report the original result or cancellation outcome without
repeating the action. Retry the archive after reconciliation.
