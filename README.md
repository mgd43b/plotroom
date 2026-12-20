# Plotroom

**Run a team of coding agents on one repo without them stepping on each other.**

[![PyPI](https://img.shields.io/pypi/v/plotroom)](https://pypi.org/project/plotroom/)
[![Python 3.14](https://img.shields.io/badge/python-3.14-blue)](https://pypi.org/project/plotroom/)
[![CI](https://github.com/mgd43b/plotroom/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/mgd43b/plotroom/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/pypi/l/plotroom)](LICENSE)

Plotroom is an MCP server for Claude Code and Codex. Each worker gets a **lane** for its branch
and work items. Sessions share a ledger of file claims, handoffs, decisions, pull requests and
post-merge work. Open a new chat after a restart or compaction and ask for a `snapshot` to
pick up where you left off.

<p align="center">
  <img src="https://raw.githubusercontent.com/mgd43b/plotroom/main/docs/assets/hero.svg" width="100%" alt="Three coding sessions connect to one Plotroom ledger over MCP. Both workers claim tests/fixtures/user.json, and the orchestrator's next() call returns a claim_overlap item before either PR exists. The ledger also shows the lanes, a MERGE verdict for PR #12, the human's decision kept word for word, and a post-merge checklist that keeps the lane open.">
</p>

**[Quick start →](#quick-start)** Run locally without a GitHub account.
[For larger setups](#for-larger-setups) covers enterprise hosts, busy repositories and remote workers.

## The problem

When several agents work on one repository, each sees only part of the work.

- **They collide.** Two sessions both edit `tests/fixtures/user.json`. You find out at merge
  time.
- **Handoffs vanish.** A session compacts or you open a new chat, and "tests is waiting on api
  for the fixture" is gone with the old context.
- **Promises get dropped.** "Verify CI after merge" was in the plan. The session that promised it
  ended, so nobody did it.
- **Your decisions get buried.** You settled something in one chat an hour ago. The agent that
  needs it is in another window and never saw it.
- **Merges are guesswork.** Is this PR's head the one that passed? Is main green right now? Did
  anyone read the review threads?

Plotroom gives every session the same answers, from one place.

## See it work

<p align="center">
  <img src="https://raw.githubusercontent.com/mgd43b/plotroom/main/docs/assets/demo.svg" width="100%" alt="Three session panes replay a run against a local Plotroom daemon. The orchestrator starts lanes api and tests. Both workers claim tests/fixtures/user.json, and the orchestrator's next() returns claim_overlap before either PR exists. The orchestrator records the decision 'api owns user.json; tests waits for it', the tests worker releases the file, and the overlap clears. The tests worker then waits on the orchestrator, whose wait wakes with lane_waiting. After the orchestrator's chat compacts, snapshot and decisions recover the lane and the exact words.">
</p>

Every call and result in the replay comes from a run against a local daemon, shortened to fit.
If you'd rather read than watch, [A session, call by call](docs/walkthrough.md) has the same run
as an abridged walkthrough, with its key results as JSON. The image also holds still when your
system asks for reduced motion.

## What you get

- **Divide the work.** The orchestrator starts lanes with `lane_start` and drafts
  [briefs](docs/features.md#lane-briefs) from tickets and existing claims. Workers `claim`
  paths. Plotroom flags overlapping claims before a PR exists and warns when a PR touches
  another lane's claimed files.
- **See what needs attention.** `next` ranks items for your role, from a blocked worker to
  a PR ready to merge. `wait` wakes on changes you can see. Use `snapshot` for the whole
  project or one lane, and [search](docs/features.md#local-search) for past messages,
  decisions, issue comments and PR descriptions.
- **Keep decisions with the work.** `decide` records your exact words, their source and the
  tickets they govern. `ask` flags unanswered questions that go stale.
  [Goals](docs/features.md#operator-goals) show which issues still fail a rule you set,
  such as “every open issue has an owner.”
- **Investigate CI failures.** Workers can inspect their own PR checks with `pr_ci` and
  read retained logs with `ci_log`. Plotroom reports failing jobs on the default branch
  and flags [possible flaky tests](docs/features.md#flake-candidates-and-ci-policy-jobs).
- **Check a merge.** [`merge_gate`](docs/features.md#local-merge-readiness) returns
  `MERGE` or `REFUSE` for a specific PR head. It checks CI, review threads, base freshness,
  file overlap and closing keywords. You can require Kodus review or use `freeze` to make the
  gate refuse every PR during a deployment. A person or clerk acts on the advice.
  `prs` shows who merged what.
- **Follow through after merge.** Plotroom [queues a merge notice](docs/lane-merge-notices.md),
  reminds owners of [checklist steps](docs/features.md#post-merge-checklists) and keeps the
  lane open until those steps are complete, moved or [declared obsolete](docs/tools.md#settle-obsolete-steps).
  A `trigger` can message a worker or notify the orchestrator when CI turns green.
- **Track spending.** [OpenRouter metering](docs/openrouter-spend.md) warns as a run
  approaches its budget and queues a stop request at the cap. The provider enforces the limit.

Each token belongs to one project and one role. The `orchestrator` assigns work, a
`worker:<name>` handles its lanes and the `clerk` checks merges. An
[`observer`](docs/running.md#give-a-session-read-only-access) has read-only access.
The `drain` and `bridge` roles handle [message delivery](docs/lane-merge-notices.md#configure-the-routes).
Every role sees every tool, and Plotroom checks permissions on each call.

[Tools by role and task →](docs/tools.md)

## Quick start

**1. Install on macOS or Linux** with [uv](https://docs.astral.sh/uv/) 0.13.8 or newer.
Upgrade Python 3.14 first for a compatible SQLite build. Plotroom needs SQLite 3.51.3 or
newer, or the 3.44.6 or 3.50.7 backport.

```sh
uv python install 3.14 --upgrade
uv tool install --python 3.14 --managed-python plotroom
```

**2. Create `~/.config/plotroom/config.toml`** with one table per worker.

```toml
[projects.myapp.workers.claude-1]
[projects.myapp.workers.codex-1]
```

**3. Start the daemon** and leave it running. If the default `127.0.0.1:8765` is busy,
Plotroom reports the port it tried. Add a top-level `port = 8766` above the first table
or use `port = 0` for a free port that local clients discover.
[`PLOTROOM_PORT` overrides the file](docs/running.md#choose-a-local-listen-port).

```sh
plotroom serve
```

**4. Issue tokens** in another terminal. Each command prints a `token_id` and a private
`token`. Use only the ID in the client settings below.

```sh
plotroom token issue --project myapp --role orchestrator
plotroom token issue --project myapp --role worker:claude-1
plotroom token issue --project myapp --role worker:codex-1
```

**5. Connect Claude Code** with the orchestrator's ID. For a Claude worker, use its own
ID in a separate checkout. A repository's local MCP entry can carry over to its worktrees.
[Directory bindings](docs/running.md#limit-a-token-to-one-directory) help prevent mistakes.

```sh
claude mcp add plotroom -- plotroom connect --stdio --existing-local --token-id ORCHESTRATOR_TOKEN_ID
```

**6. Connect Codex** with its worker ID in `~/.codex/config.toml`. This example approves all
Plotroom tools. For individual approvals, see the example below.

```toml
[mcp_servers.plotroom]
command = "plotroom"
args = ["connect", "--stdio", "--existing-local", "--token-id", "CODEX_1_TOKEN_ID"]
default_tools_approval_mode = "approve"
```

**7. Check it.** Ask each session to call `snapshot`. `data.project` should be `myapp`.

<details>
<summary><strong>Local tokens, lanes and per-tool approval</strong></summary>

- Plotroom stores the ledger under `~/.local/share/plotroom`. Token issuance saves the bearer
  in `~/.config/plotroom/tokens.json` unless you pass `--no-local`. The examples use
  `--existing-local` to connect only to an already running local daemon.
- To run without installing, use `uvx --python 3.14 --managed-python plotroom` wherever the
  examples call `plotroom`. Use an absolute path if the client can't find the executable.
- **One lane per worker** is the simplest setup. You can also
  [share a worker token across worktrees](docs/running.md#share-one-worker-token-between-lane-sessions)
  when each branch matches just one lane.
- To start a second Codex worker, override the token ID at launch with
  `codex -c 'mcp_servers.plotroom.args=["connect", "--stdio", "--existing-local", "--token-id", "TOKEN_ID"]'`.
- For per-tool approval, replace the Codex example above with the following worker settings.
  With `approval_policy = "never"` in a write-limited sandbox, approve the tools in advance.

  ```toml
  [mcp_servers.plotroom]
  command = "plotroom"
  args = ["connect", "--stdio", "--existing-local", "--token-id", "CODEX_1_TOKEN_ID"]

  [mcp_servers.plotroom.tools.snapshot]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.next]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.wait]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.ack]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.claim]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.release]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.claims]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.overlaps]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.lane_update]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.lane_ready]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.checklist_done]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.run_report]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.deploy_report]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.ingest]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.pr_ci]
  approval_mode = "approve"
  [mcp_servers.plotroom.tools.ci_log]
  approval_mode = "approve"
  ```

</details>

<details>
<summary><strong>GitHub reads and merge advice</strong></summary>

For PRs, CI, checklists and issue goals, add a repository to the project and restart the
daemon with `PLOTROOM_MYAPP_GITHUB_TOKEN` set, or use a [1Password reference](docs/secret-manager-reference.md)
or a [GitHub App](docs/features.md#github-app-credentials).

```toml
[projects.myapp.github]
repository = "owner/repository"
```

The first poll after startup reads every PR page. See [GitHub reads](docs/features.md#local-github-reads)
for permissions and [polling limits](docs/running.md#keep-githubs-rate-limit-for-your-other-tools)
for request budgets. Optional [signed webhooks](docs/features.md#wake-polling-from-github-webhooks)
at [`/webhooks/github`](docs/running.md#receive-github-webhooks) wake the poller sooner.
Interval polling continues.

Configure [`min_checks` and `ci_workflow`](docs/features.md#local-merge-readiness) for merge
advice. You can also [wait for CI on the latest main commit](docs/running.md#configure-the-main-ci-dispatch-wait).
A clerk or orchestrator can run `plotroom gate PR --head SHA --token-id TOKEN_ID` to read
the verdict as JSON. The command exits 0 for `MERGE` and 3 for `REFUSE`.

To attach a checklist with `lane_ready`, the worker supplies a PR number and head SHA.
The PR must be open at exactly that head.
Plotroom can confirm a recent push with GitHub before the next poll.

</details>

<details>
<summary><strong>Try it without credentials</strong></summary>

The test suite plays an orchestrator and its workers against temporary local daemons. You need
no agents, credentials or live repository.

```sh
git clone https://github.com/mgd43b/plotroom.git
cd plotroom
uv sync --locked --python 3.14
uv run --locked --python 3.14 python -m pytest -v \
  tests/test_lanes.py::test_local_lane_smoke \
  tests/test_claims_e2e.py::test_conflicting_claim_reported_when_made \
  tests/test_epic6_e2e.py
```

[The lane smoke test](tests/test_lanes.py) has a worker mark its lane
as waiting and the orchestrator recover that state after a daemon restart.
[The claims test](tests/test_claims_e2e.py) opens an overlap and clears it as the workers change
scope. [The brief and checklist tests](tests/test_epic6_e2e.py) draft a handoff that lists other
lanes' claims, and keep a merged lane open until its post-merge check is recorded.

</details>

<details>
<summary><strong>Run from source, host the daemon or watch for changes</strong></summary>

- Run from a [checkout](docs/running.md#run-your-own-local-instance), with
  [Docker Compose](docs/running.md#run-locally-with-docker-compose) or with the
  [Helm chart on kind](docs/running.md#run-the-helm-chart-in-local-kind).
  [Hosted clients](docs/running.md#use-a-hosted-daemon) connect over HTTPS.
- Use [`plotroom bridge`](docs/running.md#verify-the-switchboard-bridge-locally) to reach
  workers through a Switchboard relay.
- `plotroom watch` waits for a visible change, prints it and exits. Run it in a loop
  to keep watching. When nobody waits for an expected role, the orchestrator sees
  `watcher_not_running`. By default Plotroom expects the orchestrator and clerk, plus
  the drain if configured. Set `watchers = ["orchestrator"]` under `[projects.myapp]`
  for a project with only an orchestrator watching.

```sh
while true; do plotroom watch --existing-local --token-id ORCHESTRATOR_TOKEN_ID || sleep 5; done
```

</details>

## For larger setups

These features are **off by default**. Enable only the ones you need in `config.toml` and
restart the daemon. Follow each link for examples and prerequisites.

### Repositories and pull requests

Add these settings to the project's [GitHub table](docs/features.md#local-github-reads),
such as `[projects.myapp.github]`.

| Feature | Setting | What changes |
|---|---|---|
| [GitHub Enterprise Server](docs/features.md#github-enterprise-server) | `ghes_origin = "https://ghes.example.com"` | Use a fresh project with a token or App from that server. Plotroom reads only from that origin and binds the project's history to it. |
| [100+ open PRs](docs/running.md#polling-large-repositories) | `scale_mode = true` | Plotroom revalidates PR pages and batches checks in GraphQL. The gate judges each PR on its own current evidence. By default it refuses above 17 open PRs. |
| [Textual conflict map](docs/features.md#textual-conflict-advice) | `conflict_mirror = "mirrors/myapp.git"` | Plotroom uses a bare Git mirror you maintain to predict conflicts with other PRs, the default branch and queued candidates. It prompts waiting lanes to update after a conflicting PR lands. Predictions leave the gate verdict unchanged. |
| [Quiet claims](docs/tools.md#review-quiet-claims) | `claim_quiet_seconds = 86400` | Worker reports, branch activity and open PRs protect linked claims. After a day of confirmed inactivity, Plotroom suggests release. Claims never expire. Only the owning worker or orchestrator can confirm release. |
| [Stacked merge trains](docs/features.md#stacked-trains) | Both `train_max_size = 4` and `train_max_depth = 3` | Plotroom checks each ordered group of PRs against its tested base and waits for any parent train to land. After a failure it requeues the other open PRs. The [clerk or orchestrator](docs/tools.md#gate-a-stacked-train) merges the train. |

### Workers and work items

Use the project settings below, replacing `myapp` with your project ID.

| Feature | Configuration | What changes |
|---|---|---|
| [Urgent pickup and stopped workers](docs/tools.md#track-urgent-pickup) | `[projects.myapp.pickup]` with `deadline_seconds = 300` | Plotroom retries urgent messages and alerts the orchestrator to missed deadlines, reported crashes and safety stops. Add `heartbeat_seconds = 900` to detect missed heartbeats. Plotroom suggests reassignment. Only the orchestrator moves work. |
| [Per-work-item evidence](docs/features.md#work-item-evidence) | `[projects.myapp.evidence]` | Plotroom reads checks from a ticket and requests each when its release requirement is met. Failures go back to the assigned lane. Every current check needs a passing receipt. |
| [Durable remote jobs](docs/tools.md#recover-remote-jobs) | `[[projects.myapp.remote_jobs]]` with `host`, `name` and `root` per job target | Workers launch, monitor and cancel jobs. Plotroom tracks their reports and results across disconnects. It never connects to job hosts. |
| [External decision log](docs/tools.md#link-an-external-decision-log) | `decision_log = "decisions/{entry_id}.md"` in `[projects.myapp]` | Record a decision or question by reference. Plotroom stores the location without reading it. A reference supplies neither verified words nor approval. Full copies remain the default. |

## Status

This README describes `main`, which can be ahead of the [GitHub release], [PyPI package]
and [GHCR image]. The [Helm OCI chart] ships separately.

Tests for [larger setups](#for-larger-setups) use test servers and fixtures, including
[150 open PRs](tests/test_github_scale.py). The [reconnect test](tests/test_larger_setup_reconnect.py)
checks delayed train landing and delivery of conflict prompts and evidence requests across
two restarts at both 256 and 2,000 tokens per reply. Live verification on a GitHub Enterprise
Server, a merge queue and a remote worker fleet is still pending. Plotroom's own merge and
branch update operations run only in test fixtures.

**Upgrading.** Version 0.11.0 added ledger migrations `0033` through `0039`. Revision `0040`
adds indexes for [decision and ask pages](docs/tools.md#page-through-decisions-and-asks)
and pending ask checks.
On startup Plotroom backs up each existing ledger in `migration-backups/` before applying
pending migrations, even with the features off. A small setup needs no configuration change.

<details>
<summary><strong>Live trials and remaining checks</strong></summary>

- Tests covered [GitHub polling](https://github.com/mgd43b/plotroom/issues/29),
  [local and Docker Compose runs](https://github.com/mgd43b/plotroom/issues/46) and
  [Claude Code and Codex on kind](https://github.com/mgd43b/plotroom/issues/123).
  The [kind trial](_bmad-output/initiative-orchestration-control-plane/tickets/epic-one-inbox/epic-one-inbox-retrospective.md#live-witnesses-on-december-10-re-evaluated)
  also covered GitHub App token renewal and a Switchboard round trip.
- Live trials verified a [merge verdict](https://github.com/mgd43b/plotroom/issues/405)
  on a copy of a ledger, [eight sessions sharing a worker token](https://github.com/mgd43b/plotroom/issues/375),
  [hosted HTTPS sessions](https://github.com/mgd43b/plotroom/issues/484),
  [webhook wake-ups](https://github.com/mgd43b/plotroom/issues/494) and
  [1Password token lookup](https://github.com/mgd43b/plotroom/issues/274).
- Open checks cover [automatic branch updates](https://github.com/mgd43b/plotroom/issues/67),
  [each merge rule on a live test repository](https://github.com/mgd43b/plotroom/issues/278),
  [a day running this repository's clerk on Plotroom](https://github.com/mgd43b/plotroom/issues/110)
  and [setting up both clients from the docs alone](https://github.com/mgd43b/plotroom/issues/283).

</details>

[GitHub release]: https://github.com/mgd43b/plotroom/releases/latest
[PyPI package]: https://pypi.org/project/plotroom/
[GHCR image]: https://github.com/mgd43b/plotroom/pkgs/container/plotroom
[Helm OCI chart]: https://github.com/mgd43b/plotroom/pkgs/container/charts%2Fplotroom

<a id="track-openrouter-spend"></a>

## Documentation

| Doc | What's in it |
|---|---|
| [What Plotroom does](docs/tools.md) | The main tools, grouped by job |
| [A session, call by call](docs/walkthrough.md) | The demo's run as text, abridged, with its key results as JSON |
| [Running Plotroom](docs/running.md) | From a checkout, Docker Compose, the Helm chart on kind, backups, the Switchboard bridge |
| [Features and configuration](docs/features.md) | GitHub reads, conflict maps, merge gates, trains, evidence, checklists, goals and search |
| [Lane merge notices](docs/lane-merge-notices.md) | Telling a worker its PR merged, and the routes to reach it |
| [Secret-manager references](docs/secret-manager-reference.md) | Naming the GitHub token by a 1Password reference |
| [OpenRouter spend](docs/openrouter-spend.md) | Metering a run's spend against its cap |
| [Releasing and publishing](docs/releasing.md) | Releasing to PyPI and GHCR, and publishing the Helm chart |
| [Auto-merge and the Merge gate](docs/auto-merge.md) | How this repository's own PRs reach `main` |
| [Contributing](CONTRIBUTING.md) | The checks CI runs, the parallel test run, and finding slow and hung tests |

## How it's built

One daemon locks its data directory and can serve several projects. Each project has its
own SQLite database with an append-only event log. Workers connect through a local stdio
proxy or a hosted MCP endpoint. GitHub polling works without a public webhook endpoint.

- [Architecture](_bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md)
- [Initiative and epics](_bmad-output/initiative-orchestration-control-plane/initiative-orchestration-control-plane.md)
- [How this repository coordinates its own development](coordination/README.md)

## License

[MIT](LICENSE)
