"""Disposable validators for the existing GitHub projection, scoped to a single reader."""

from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
from itertools import batched
from json import dumps

import httpx

from plotroom.adapters.github import GitHubRateLimited, GitHubUnavailable
from plotroom.adapters.github.budget import ScaleDeferred
from plotroom.adapters.github.read import (
    GitHubReadClient,
    GitHubShapeError,
    Row,
    SummaryFieldError,
    number,
    obj,
    rows,
    string,
)
from plotroom.core.events import format_time
from plotroom.core.github import PULL_DETAIL_ATTEMPT_PREFIX, PullRequest, valid_git_sha
from plotroom.core.github_projection import (
    CHECKS,
    COMMIT_STATUSES,
    FILES,
    KODUS_REVIEW,
    LABELS,
    PULL_TEXT,
    THREADS,
    GitHubResource,
)
from plotroom.core.ledger import Ledger
from plotroom.core.merge_flakes import JUNIT_OPEN_STATES
from plotroom.core.merge_gate import GateSnapshot
from plotroom.core.merge_overlap import PULL_COMPARISON, pinned_overlap
from plotroom.core.unit_of_work import UnitOfWork
from plotroom.ports.clock import Clock

BATCH = 10


class _RevisionChanged(ValueError):
    """The batch no longer agrees with the list that selected this PR."""


def _nodes(value: object, limit: int = 100) -> list[Row]:
    page = obj(value)
    nodes = rows(page["nodes"])
    total = page["totalCount"]
    ids = {string(node["id"]) for node in nodes}
    if (
        type(total) is not int
        or not len(ids) == total == len(nodes) <= limit
        or "" in ids
        or obj(page["pageInfo"])["hasNextPage"] is not False
    ):
        raise ValueError("incomplete summary connection")
    return nodes


@dataclass(frozen=True)
class Summary:
    digest: bytes
    base_ref: str
    base_sha: str
    runs: dict[str, tuple[int, str, str, str]]
    events: list[tuple[str, str, str, str | None, str | None]]
    threads: dict[str, bool]
    labels: set[str]
    statuses: dict[str, tuple[str, int | None, str]]
    body: str
    checks: dict[str, Row]


def _summary(pull: PullRequest, row: Row) -> Summary:
    base = string(row["baseRefOid"])
    ref = string(row["baseRefName"])
    if (
        number(row["number"]) != pull.number
        or row["state"] != "OPEN"
        or row["isDraft"] is not pull.draft
        or type(row["isDraft"]) is not bool
        or format_time(datetime.fromisoformat(string(row["updatedAt"]))) != pull.updated_at
        or row["headRefName"] != pull.branch
        or row["headRefOid"] != pull.head_sha
        or string(obj(row["headRepository"])["nameWithOwner"]).lower() != pull.head_repository
        or not ref
        or not valid_git_sha(base)
    ):
        raise _RevisionChanged
    [last] = rows(obj(row["commits"])["nodes"])
    commit = obj(last["commit"])
    if commit["oid"] != pull.head_sha:
        raise _RevisionChanged
    runs: dict[str, tuple[int, str, str, str]] = {}
    checks: dict[str, Row] = {}
    for suite in _nodes(commit["checkSuites"], 10):
        app = obj(suite["app"])
        app_id = number(app["databaseId"])
        for run in _nodes(suite["checkRuns"]):
            node = string(run["id"])
            if node in runs or not node.strip():
                raise ValueError("ambiguous check attempt")
            conclusion = run["conclusion"]
            runs[node] = (
                app_id,
                string(run["name"]),
                string(run["status"]).lower(),
                "" if conclusion is None else string(conclusion).lower(),
            )
            checks[node] = {**run, "app": app, "matches": suite.get("matchingPullRequests")}
    status = commit["status"]
    contexts = [] if status is None else rows(obj(status)["contexts"])
    statuses: dict[str, tuple[str, int | None, str]] = {}
    for entry in contexts:
        node = string(entry["id"])
        if not node.strip() or node in statuses:
            raise ValueError("ambiguous latest commit status")
        creator = entry["creator"]
        identifier = None if creator is None else obj(creator).get("databaseId")
        statuses[node] = (
            string(entry["context"]).casefold(),
            number(identifier) if identifier is not None else None,
            string(entry["state"]).lower(),
        )
    threads: dict[str, bool] = {}
    for thread in _nodes(row["reviewThreads"]):
        if type(thread["isResolved"]) is not bool:
            raise ValueError("invalid thread")
        threads[thread["id"]] = thread["isResolved"]
    labels = {string(label["name"]) for label in _nodes(row["labels"])}
    reviews = _nodes(row["reviews"])
    for review in reviews:
        string(review["state"])
        string(review["updatedAt"])
    events: list[tuple[str, str, str, str | None, str | None]] = []
    for event in _nodes(row["timelineItems"]):
        name = string(obj(event["label"])["name"])
        actor = obj(event["actor"]) if event["actor"] is not None else None
        action = {"LabeledEvent": "labeled", "UnlabeledEvent": "unlabeled"}[
            string(event["__typename"])
        ]
        login = string(actor["login"]) if actor is not None else None
        kind = string(actor["__typename"]) if actor is not None else None
        events.append((event["id"], name, action, login, kind))
    digest = sha256(dumps(row, sort_keys=True).encode()).digest()
    return Summary(
        digest, ref, base, runs, events, threads, labels, statuses, string(row["body"]), checks
    )


@dataclass(frozen=True)
class Validator:
    pull: PullRequest
    digest: bytes
    generations: dict[str, int]
    reusable: bool
    eligible: bool
    main_tip: str
    base_sha: str


class ScalePoll:
    """The cache stores fingerprints, never a second copy of the detail projection."""

    def __init__(self, api: GitHubReadClient, ledger: Ledger, clock: Clock) -> None:
        self.api = api
        self.ledger = ledger
        self.clock = clock
        self.valid: dict[int, Validator] = {}
        self._deferred: dict[int, Validator] = {}
        self.before: dict[int, Summary] = {}
        self.total = 0
        self.resume: int | None = None
        self.interrupted: GitHubRateLimited | ScaleDeferred | None = None

    def confirmed(self, snapshot: GateSnapshot) -> bool:
        pull = snapshot.pull
        if not pull or not (valid := self.valid.get(pull.number)) or not valid.eligible:
            return False
        resources = {
            CHECKS: snapshot.checks,
            COMMIT_STATUSES: snapshot.commit_statuses,
            LABELS: snapshot.labels,
            THREADS: snapshot.threads,
            PULL_COMPARISON: snapshot.comparison,
            PULL_TEXT: snapshot.pull_text,
            KODUS_REVIEW: snapshot.kodus_review,
        }
        return replace(pull, as_of=valid.pull.as_of) == valid.pull and all(
            resource is not None and resource.complete and resource.generation == generation
            for name, generation in valid.generations.items()
            if name != FILES
            for resource in (resources[name],)
        )

    def matches_base(self, number: int, sha: str) -> bool:
        validated = self.valid.get(number)
        return validated is not None and validated.base_sha == sha

    def progress(self) -> None:
        if self.api.budget:
            self.api.budget.progress = len(self.valid), self.total - len(self.valid)

    async def _observe(
        self, client: httpx.AsyncClient, token: str, pulls: Collection[PullRequest]
    ) -> dict[int, Summary]:
        result: dict[int, Summary] = {}
        self.interrupted = None
        capabilities = self.api.capabilities
        review = self.ledger.merge_gate_policy.kodus_review
        for batch in batched(pulls, BATCH, strict=False):
            try:
                data = await self.api.pull_summaries(
                    client,
                    token,
                    tuple(p.number for p in batch),
                    kodus=review is not None,
                )
            except (GitHubRateLimited, ScaleDeferred) as exc:
                self.resume = batch[0].number
                self.interrupted = exc
                break
            except SummaryFieldError, GitHubShapeError:
                # A malformed envelope or unscoped error invalidates every alias.
                if capabilities:
                    capabilities.failed_summaries.update(p.number for p in batch)
                continue
            except (
                GitHubUnavailable,
                httpx.RequestError,
                KeyError,
                ValueError,
                TypeError,
                OverflowError,
            ):
                continue
            for pull in batch:
                alias = f"p{pull.number}"
                try:
                    row = obj(data[alias])
                    summary = _summary(pull, row)
                    result[pull.number] = summary
                    if capabilities:
                        _check_summary_fields(row, summary, review.app_id if review else None)
                except _RevisionChanged:
                    # Repeating a stale conditional list must not strand a moved head.
                    self.ledger.scale_reconcile_due = True
                except KeyError, ValueError, TypeError, OverflowError:
                    # Includes excluded aliases, truncated connections and missing fields.
                    if capabilities:
                        capabilities.failed_summaries.add(pull.number)
                else:
                    if capabilities:
                        capabilities.failed_summaries.discard(pull.number)
        return result

    async def _resources(
        self, uow: UnitOfWork, pull: PullRequest, *, gate_only: bool = False, eligible: bool = True
    ) -> dict[str, GitHubResource]:
        policy = self.ledger.merge_gate_policy
        keys = [CHECKS, THREADS, LABELS]
        if not gate_only:
            keys.append(FILES)
        if policy.min_checks:
            keys.append(COMMIT_STATUSES)
        if policy.ci_workflow:
            keys.append(PULL_TEXT)
            if eligible:
                keys.append(PULL_COMPARISON)
        if policy.kodus_review:
            keys.append(KODUS_REVIEW)
        resources: dict[str, GitHubResource] = {}
        for key in keys:
            scope = pull.head_sha if key in (CHECKS, COMMIT_STATUSES) else str(pull.number)
            resource = await uow.github_resource(pull.repository, key, scope)
            if not resource or not resource.complete:
                return {}
            resources[key] = resource
        return resources

    async def prepare(
        self,
        client: httpx.AsyncClient,
        token: str,
        main: GitHubResource | None,
        live: frozenset[str] | None,
    ) -> tuple[PullRequest, ...]:
        async def ordered(uow: UnitOfWork) -> tuple[PullRequest, ...]:
            pulls = await uow.open_pulls(self.api.repository)
            attempts: dict[int, tuple[str, int, int]] = {}
            for p in pulls:
                mark = await uow.fetch_cursor(
                    p.repository, f"{PULL_DETAIL_ATTEMPT_PREFIX}{p.number}"
                )
                attempts[p.number] = (
                    mark.as_of if mark else "",
                    mark.generation if mark else 0,
                    p.number,
                )
            return tuple(sorted(pulls, key=lambda p: attempts[p.number]))

        pulls = await self.ledger.run("system", ordered)
        if self.api.capabilities:
            self.api.capabilities.failed_summaries.intersection_update(p.number for p in pulls)
        previous = {**self._deferred, **self.valid}
        self._deferred, self.valid = {}, {}
        self.total = len(pulls)
        self.progress()
        if live is not None:
            pulls = tuple(p for p in pulls if str(p.number) in live)
        if self.resume is not None:
            start = next((i for i, p in enumerate(pulls) if p.number == self.resume), 0)
            pulls = pulls[start:] + pulls[:start]
            self.resume = None
        at = format_time(self.clock.now())
        self.before = await self._observe(client, token, pulls)

        async def reuse(uow: UnitOfWork) -> tuple[PullRequest, ...]:
            needed: list[PullRequest] = []
            for p in pulls:
                summary = self.before.get(p.number)
                if summary is None:
                    continue
                prior = previous.get(p.number)
                if not (
                    prior
                    and prior.reusable
                    and prior.digest == summary.digest
                    and replace(prior.pull, as_of=p.as_of) == p
                    and main
                    and main.complete
                    and (summary.base_ref == main.attributes["branch"]) == prior.eligible
                    and (not prior.eligible or prior.main_tip == main.attributes["head_sha"])
                ):
                    needed.append(p)
                    continue
                resources = await self._resources(uow, p, eligible=prior.eligible)
                if {key: r.generation for key, r in resources.items()} != prior.generations:
                    needed.append(p)
                    continue
                for key, resource in resources.items():
                    scope = p.head_sha if key in (CHECKS, COMMIT_STATUSES) else str(p.number)
                    await uow.save_github_resource(
                        p.repository, key, scope, replace(resource, as_of=at)
                    )
                self.valid[p.number] = replace(prior, pull=p)
            return tuple(needed)

        needed = await self.ledger.run("system", reuse)
        self.progress()
        if self.interrupted:
            # Keep the old fingerprints for the next revalidation, never for this verdict.
            self._deferred = {
                p.number: previous[p.number]
                for p in pulls
                if p.number not in self.before and p.number in previous
            }
            raise self.interrupted
        return needed

    async def rebind_head(self, sha: str) -> None:
        """A sibling PR or main has just refreshed this head's shared checks."""
        siblings = [v for v in self.valid.values() if v.pull.head_sha == sha]
        if not siblings:
            return

        async def rebind(uow: UnitOfWork) -> None:
            for prior in siblings:
                p = prior.pull
                resources = await self._resources(uow, p, eligible=prior.eligible)
                if (
                    not resources
                    or not _agrees(resources, self.before[p.number])
                    or any(
                        resource.generation != prior.generations[key]
                        for key, resource in resources.items()
                        if key not in (CHECKS, COMMIT_STATUSES)
                    )
                ):
                    self.valid.pop(p.number)
                    continue
                self.valid[p.number] = replace(
                    prior,
                    generations={key: resource.generation for key, resource in resources.items()},
                )

        await self.ledger.run("system", rebind)
        self.progress()

    async def confirm(
        self,
        client: httpx.AsyncClient,
        token: str,
        pulls: Collection[PullRequest],
        main: GitHubResource | None,
        *,
        gate_only: bool,
    ) -> None:
        if not pulls or main is None or not main.complete:
            return
        after = await self._observe(client, token, pulls)

        async def validate(uow: UnitOfWork) -> None:
            for p in pulls:
                summary = after.get(p.number)
                if not summary or summary != self.before.get(p.number):
                    continue
                eligible = summary.base_ref == main.attributes["branch"]
                if await uow.pull_request(p.repository, p.number) != p:
                    continue
                cursor = await uow.fetch_cursor(
                    p.repository, f"{PULL_DETAIL_ATTEMPT_PREFIX}{p.number}"
                )
                if not cursor or (eligible and cursor.watermark != f"{p.updated_at}:{p.version}"):
                    continue
                resources = await self._resources(uow, p, gate_only=gate_only, eligible=eligible)
                if not resources or not _agrees(resources, summary):
                    continue
                # The PR base can lag the branch. Its files and the summary must agree,
                # while the comparison must cover the independently observed live tip.
                tip = main.attributes["head_sha"]
                if (
                    eligible
                    and self.ledger.merge_gate_policy.ci_workflow
                    and (
                        pinned_overlap(resources[PULL_COMPARISON], p, summary.base_ref, tip) is None
                    )
                ):
                    continue
                if gate_only and summary.base_sha != tip:
                    files = await uow.github_resource(p.repository, FILES, str(p.number))
                    if (
                        not files
                        or not files.complete
                        or files.attributes.get("base_sha") != summary.base_sha
                    ):
                        continue
                checks = resources[CHECKS]
                reusable = not (
                    gate_only
                    or (KODUS_REVIEW in resources and not _review_bound(resources, summary))
                    or any(
                        details.get("junit_state") in JUNIT_OPEN_STATES
                        for details in (
                            *(row.details for row in checks.records),
                            *(
                                old["details"]
                                for old in checks.attributes.get("prior_failures", {}).values()
                            ),
                        )
                    )
                )
                self.valid[p.number] = Validator(
                    p,
                    summary.digest,
                    {k: r.generation for k, r in resources.items()},
                    reusable,
                    eligible,
                    tip,
                    summary.base_sha,
                )

        await self.ledger.run("system", validate)
        self.progress()
        if self.interrupted:
            raise self.interrupted


def _check_summary_fields(row: Row, summary: Summary, review_app: int | None) -> None:
    """Check fields used outside the digest before clearing a diagnostic, independently of reuse."""
    for thread in rows(obj(row["reviewThreads"])["nodes"]):
        string(thread["path"])
        if thread["line"] is not None:
            number(thread["line"])
    for run in summary.checks.values():
        if run["app"]["databaseId"] == review_app:
            string(run["app"]["slug"])
            _review_matches(run)
            if not {"summary", "startedAt", "completedAt"} <= run.keys():
                raise GitHubShapeError("missing review fields")
            if run["status"] == "COMPLETED":
                datetime.fromisoformat(string(run["startedAt"]))
                datetime.fromisoformat(string(run["completedAt"]))


def _review_matches(run: Row) -> list[list[int | str]]:
    return [
        [
            number(p["number"]),
            number(p["databaseId"]),
            number(obj(p["repository"])["databaseId"]),
            number(obj(p["headRepository"])["databaseId"]),
            string(p["headRefOid"]),
        ]
        for p in _nodes(run["matches"], 10)
    ]


def _review_bound(resources: dict[str, GitHubResource], summary: Summary) -> bool:
    """Only reuse an associated completed review. Cadence and review forms need live reads."""
    evidence = resources[KODUS_REVIEW].attributes
    if evidence.get("mode") != "reviewed":
        return False
    for check in resources[CHECKS].records:
        if check.fields["id"] != evidence.get("check_id"):
            continue
        details = check.details
        run = summary.checks.get(details.get("node_id", ""))
        association = details.get("review_association")
        if not run or not association:
            return False
        try:
            return (
                run["app"]["slug"] == evidence["app_slug"]
                and run["summary"] == details["review_summary"]
                and datetime.fromisoformat(string(run["startedAt"])).timestamp()
                == details["started_at"]
                and datetime.fromisoformat(string(run["completedAt"])).timestamp()
                == details["completed_at"]
                and association in _review_matches(run)
            )
        except ValueError, TypeError, OverflowError, OSError, KeyError:
            return False
    return False


def _agrees(resources: dict[str, GitHubResource], summary: Summary) -> bool:
    """A successful REST read that contradicts the independent summary cannot be reused."""
    runs = {
        r.details.get("node_id"): (
            r.details.get("app_id"),
            r.fields["name"],
            r.fields["status"],
            r.fields.get("conclusion") or "",
        )
        for r in resources[CHECKS].records
    }
    if len(runs) != len(resources[CHECKS].records):
        return False
    if (
        KODUS_REVIEW in resources
        and any(
            r.details.get("review_association")
            and r.fields["id"] == resources[KODUS_REVIEW].attributes.get("check_id")
            and resources[KODUS_REVIEW].attributes.get("mode") == "reviewed"
            for r in resources[CHECKS].records
        )
        and not _review_bound(resources, summary)
    ):
        return False
    if (
        runs != summary.runs
        or {r.key: r.fields["resolved"] for r in resources[THREADS].records} != summary.threads
    ):
        return False
    events = [
        (
            r.details.get("node_id"),
            r.fields["name"],
            r.fields["action"],
            r.fields.get("actor"),
            r.details.get("actor_type"),
        )
        for r in resources[LABELS].records
    ]
    if events != summary.events or set(resources[LABELS].attributes["labels"]) != summary.labels:
        return False
    if (files := resources.get(FILES)) and (
        files.attributes["base_ref"],
        files.attributes["base_sha"],
    ) != (summary.base_ref, summary.base_sha):
        return False
    if (text := resources.get(PULL_TEXT)) and text.attributes["body"] != summary.body:
        return False
    if statuses := resources.get(COMMIT_STATUSES):
        latest: dict[tuple[str, int], tuple[str, str | None]] = {}
        for row in statuses.records:
            latest.setdefault(
                (row.fields["context"].casefold(), row.fields["creator_id"]),
                (row.fields["state"], row.details.get("node_id")),
            )
        # A missing GraphQL actor never substitutes for a publisher. Match the exact
        # REST status node, whose creator was independently required by the reader.
        for node, (context, publisher, state) in summary.statuses.items():
            if publisher is None:
                matches = [
                    key
                    for key, (_, identity) in latest.items()
                    if key[0] == context and identity == node
                ]
                if len(matches) != 1:
                    return False
                key = matches[0]
            else:
                key = context, publisher
            current = latest.pop(key, None)
            if not current or current[0] != state:
                return False
        if latest:
            return False
        if statuses.attributes.get("checks_generation") != resources[CHECKS].generation:
            return False
    return True
