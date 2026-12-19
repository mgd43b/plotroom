"""Scheduled polling on two independently revalidated pages of a custom HTTPS host."""

import asyncio
import json
import logging
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import httpx
import pytest

from fakes import FixedClock
from plotroom.adapters.github import (
    GitHubPoller,
    GitHubUnavailable,
    LocalGitHubCredential,
    PullRequestFetcher,
)
from plotroom.adapters.github.budget import RateBudget, RateFloor
from plotroom.adapters.github.details import GitHubDetailPoller
from plotroom.adapters.github.enterprise import GitHubEnterprise
from plotroom.adapters.github.read import GitHubReadClient
from plotroom.adapters.github.wake import ForcedAllowance, ForcedReadStopped
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.app.config import ConfigError
from plotroom.core.catalog import build_catalog
from plotroom.core.ledger import Ledger
from plotroom.core.merge_gate import GatePolicy, GateSnapshot
from plotroom.core.snapshot import render_snapshot
from plotroom.core.trains import TrainLimits
from test_github_ghes import ORIGIN, REST, settings
from test_github_webhooks import SECRET, Clock, Delivery, pull_event, receiver_for, sign
from test_kodus_review import APP, check
from test_merge_controller_e2e import API, MAIN, NOW, REPO, WORKFLOW, Pull, Repository, Row, Run

# Limits are fixed before making any reads, including boundary and revision confirmations.
COLD = 4000, 4000, 500
CHANGED = 100, 70, 150
STEADY = 50, 20, 150


def connection(nodes: list[Row]) -> Row:
    return {"nodes": nodes, "totalCount": len(nodes), "pageInfo": {"hasNextPage": False}}


class Host:
    def __init__(self, count: int) -> None:
        self.repo = Repository()
        self.cloud = False
        self.repo.add(*(Pull(n) for n in range(1, count + 1)))
        self.trace: list[tuple[str, int, int, int]] = []
        self.remaining = 10000
        self.validator = True
        self.incomplete = 0
        self.push = 0
        self.move_base = 0
        self.clock = FixedClock()
        self.individual: set[int] = set()

    def summary(self, pull: Pull) -> Row:
        row = pull.row()
        head = next(p for p in self.repo.pulls.values() if p.head == pull.head)
        statuses = self.repo.statuses.get(pull.head, [])
        threads = connection(
            [
                {"id": f"thread-{i}", "isResolved": False, "path": pull.path, "line": 1}
                for i in range(pull.threads)
            ]
        )
        if pull.number == self.incomplete:
            threads["pageInfo"]["hasNextPage"] = True
        contexts = connection(
            [
                {
                    "__typename": "CheckRun",
                    "id": str(head.number * 10 + index),
                    "name": f"check-{index}",
                    "status": "COMPLETED",
                    "conclusion": str(value).upper(),
                    "startedAt": None,
                    "completedAt": None,
                    "summary": None,
                }
                for index, value in enumerate(head.checks)
            ]
        )
        return {
            "number": pull.number,
            "updatedAt": row["updated_at"],
            "headRefOid": pull.head,
            "headRefName": row["head"]["ref"],
            "headRepository": {"nameWithOwner": REPO},
            "baseRefName": "main",
            "baseRefOid": "9" * 40 if self.move_base == pull.number else MAIN,
            "isDraft": False,
            "state": "OPEN",
            "body": pull.body,
            "reviewThreads": threads,
            "reviews": connection([]),
            "labels": connection([{"id": name, "name": name} for name in pull.labels]),
            "timelineItems": connection(
                [
                    {
                        "__typename": "LabeledEvent",
                        "id": f"label-{i}",
                        "actor": {"login": actor, "__typename": "User"},
                        "label": {"name": name},
                    }
                    for i, (name, actor) in enumerate(pull.labels.items(), start=1)
                ]
            ),
            "commits": {
                "nodes": [
                    {
                        "commit": {
                            "oid": pull.head,
                            "status": {
                                "contexts": [
                                    {
                                        "id": str(r["id"]),
                                        "context": r["context"],
                                        "state": r["state"].upper(),
                                        "creator": {"databaseId": r["creator"]["id"]}
                                        if r["creator"]
                                        else None,
                                    }
                                    for r in statuses
                                ]
                            }
                            if isinstance(statuses, list) and statuses
                            else None,
                            "checkSuites": connection(
                                [
                                    {
                                        "id": "suite",
                                        "app": {"databaseId": 7, "slug": "fixture"},
                                        "checkRuns": contexts,
                                    }
                                ]
                            ),
                        }
                    }
                ]
            },
        }

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url).startswith(
            "https://api.github.com/" if self.cloud else ORIGIN + "/api/"
        )
        assert request.headers["authorization"] == "Bearer fixture"
        graphql = request.url.path == ("/graphql" if self.cloud else "/api/graphql")
        path = "/graphql" if graphql else request.url.path.removeprefix("/api/v3")
        route = path.removeprefix(f"/repos/{REPO}")
        doc: Row = json.loads(request.content) if graphql else {}
        if graphql:
            assert ("rateLimit { cost }" in doc["query"]) is not self.cloud
        if route == "/pulls":
            page = int(request.url.params["page"])
            pulls = list(self.repo.pulls.values())
            rows = [pull.row() for pull in pulls[(page - 1) * 100 : page * 100]]
            tag = '"' + sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest() + '"'
            headers = {"ETag": tag} if self.validator else {}
            if page * 100 < len(pulls):
                headers["Link"] = f'<{REST}{path}?page={page + 1}>; rel="next"'
            if request.headers.get("If-None-Match") == tag:
                response = httpx.Response(304)
            else:
                response = httpx.Response(200, json=rows, headers=headers)
        elif graphql and "ScalePulls" in doc["query"]:
            values = {
                f"p{n}": self.summary(self.repo.pulls[int(n)])
                for n in re.findall(r"p(\d+): pullRequest", doc["query"])
            }
            assert values
            response = httpx.Response(
                200, json={"data": {"repository": {"nameWithOwner": REPO, **values}}}
            )
        else:
            if graphql:
                self.individual.add(doc["variables"]["number"])
                # The shared repository double matches its original unmetered queries.
                doc["query"] = doc["query"].replace("  rateLimit { cost }\n", "")
            elif match := re.match(r"/(?:pulls|issues)/(\d+)", route):
                self.individual.add(int(match[1]))
            elif route.startswith(("/commits/", "/compare/")):
                self.individual.update(
                    p.number for p in self.repo.pulls.values() if p.head in route
                )
            adapted = httpx.Request(
                request.method,
                API + path,
                params=request.url.params,
                headers=request.headers,
                content=json.dumps(doc).encode() if graphql else request.content,
            )
            response = self.repo.handle(adapted)
            if response.status_code == 200 and route.endswith("/check-runs"):
                data = response.json()
                for run in data["check_runs"]:
                    run.setdefault("node_id", str(run["id"]))
                    run.setdefault("app", {"id": 7, "slug": "fixture"})
                response = httpx.Response(200, json=data)
            if response.status_code == 200 and route.endswith("/events"):
                events = response.json()
                for event in events:
                    event["node_id"] = f"label-{event['id']}"
                response = httpx.Response(200, json=events)
            if self.push and route == f"/pulls/{self.push}/commits":
                self.repo.pulls[self.push].head_version += 1
                self.push = 0
        rest = int(not graphql and response.status_code != 304)
        points = 2 if graphql and "ScalePulls" in doc["query"] else int(graphql)
        self.trace.append((route, response.status_code, rest, points))
        self.remaining -= rest
        response.headers.update(
            {
                "X-RateLimit-Resource": "graphql" if graphql else "core",
                "X-RateLimit-Remaining": str(8000 if graphql else self.remaining),
                "X-RateLimit-Limit": "10000",
                "X-RateLimit-Reset": str(int(self.clock.now().timestamp()) + 600),
            }
        )
        if graphql and response.status_code == 200:
            payload = response.json()
            payload["data"]["rateLimit"] = {"cost": points}
            response = httpx.Response(
                200,
                json=payload,
                headers={k: v for k, v in response.headers.items() if k.startswith("x-")},
            )
        return response

    def measure(self, limits: tuple[int, int, int]) -> tuple[int, int, int]:
        measured = (
            len(self.trace),
            sum(r for _, _, r, _ in self.trace),
            sum(g for _, _, _, g in self.trace),
        )
        assert all(cost <= cap for cost, cap in zip(measured, limits, strict=True)), measured
        return measured


@dataclass
class Rig:
    host: Host
    ledger: Ledger
    poller: GitHubPoller
    details: GitHubDetailPoller
    client: httpx.AsyncClient
    budget: RateBudget

    async def cycle(self) -> None:
        self.host.trace.clear()
        self.host.individual.clear()
        if await self.poller.poll(self.client):
            await self.details.poll(self.client)
        await self.poller._note_spend()  # pyright: ignore[reportPrivateUsage]

    async def verdict(self, n: int, *, pinned: bool = False) -> str:
        head = self.host.repo.pulls[n].head if pinned else None
        return (await self.ledger.merge_gate("clerk", n, expected_head_sha=head)).verdict

    async def event(self, n: int) -> str:
        last = await self.ledger.run("system", lambda uow: uow.latest_merge_verdict(REPO, n))
        assert last
        return str(last.fields["verdict"])


@asynccontextmanager
async def rig(
    directory: Path,
    host: Host,
    *,
    scale: bool = True,
    kodus: bool = False,
    train_limits: TrainLimits | None = None,
) -> AsyncGenerator[Rig]:
    clock = host.clock
    host.cloud = not scale
    enterprise = None if host.cloud else GitHubEnterprise(ORIGIN)
    config = settings(directory, 'min_checks = 2\nci_workflow = "ci.yml"').github["demo"]
    base = enterprise.rest if enterprise else config.api_url
    store = SqliteStore("fixture", directory)
    await store.migrate()
    policy = (
        GatePolicy(2, ci_workflow=WORKFLOW, scale_mode=True, kodus_review=APP if kodus else None)
        if scale
        else config.merge_gate_policy
    )
    ledger = Ledger(
        store,
        build_catalog(frozenset(), github_repository=REPO),
        clock,
        github_repository=REPO,
        merge_gate_policy=policy,
        train_limits=train_limits,
        live_merge_controller=True,
    )
    ledger.start()
    credential = LocalGitHubCredential("TOKEN", {"TOKEN": "fixture"}, None)
    budget = RateBudget(clock, RateFloor(count=1000) if scale else config.rate_floor)
    fetcher = PullRequestFetcher(base, REPO, budget, enterprise=enterprise, scale_mode=scale)
    poller = GitHubPoller(ledger, clock, REPO, credential, fetcher, 60, budget)
    api = GitHubReadClient(base, REPO, budget, enterprise=enterprise)
    details = GitHubDetailPoller(ledger, clock, api, credential, ci_workflow=WORKFLOW)
    async with httpx.AsyncClient(transport=httpx.MockTransport(host.handle)) as client:

        def fixture_client(_credential: object) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.MockTransport(host.handle))

        async def confirm(snapshot: GateSnapshot) -> GateSnapshot | None:
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(
                    "plotroom.adapters.github.details.repository_client",
                    fixture_client,
                )
                return await details.confirm_gate(snapshot)

        ledger.confirm_merge_gate = confirm
        try:
            yield Rig(host, ledger, poller, details, client, budget)
        finally:
            await ledger.stop()
            await store.close()


def test_scale_is_explicit(tmp_path: Path) -> None:
    assert not settings(tmp_path, "").github["demo"].merge_gate_policy.scale_mode
    assert settings(tmp_path, "scale_mode = true").github["demo"].merge_gate_policy.scale_mode
    with pytest.raises(ConfigError, match="scale_mode"):
        settings(tmp_path, 'scale_mode = "yes"')


async def test_150_open(tmp_path: Path) -> None:
    host = Host(150)
    async with rig(tmp_path, host) as poll:
        for limits, changed in [
            (COLD, set(range(1, 151))),
            (CHANGED, {2, 149}),
            (STEADY, set[int]()),
        ]:
            if limits == CHANGED:
                for n in changed:
                    host.repo.pulls[n].head_version += 1
            host.clock.advance(70)
            await poll.cycle()
            measured = host.measure(limits)
            assert host.individual == changed
            report = poll.ledger.github_poll
            assert report is not None
            assert (report["completed"], report["deferred"]) == (150, 0)
            cost = report["by_caller"]["cycle"]
            assert (cost["requests"], cost["rest_units"], cost["graphql_points"]) == measured
            if limits == STEADY:
                assert cost["not_modified"] >= 2
            assert await poll.event(150) == "MERGE"
        assert await poll.verdict(150, pinned=True) == "MERGE"
        host.repo.pulls[2].threads = 1
        host.repo.pulls[149].checks = ("failure", "success")
        await poll.cycle()
        assert host.individual == {2, 149}
        host.measure(CHANGED)
        assert poll.ledger.github_poll is not None
        assert poll.ledger.github_poll["by_caller"]["confirm_gate"]["requests"] > 0
        assert await poll.event(2) == await poll.verdict(149, pinned=True) == "REFUSE"


async def test_moving_and_partial_evidence(tmp_path: Path) -> None:
    host = Host(3)
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        assert await poll.event(1) == "MERGE"
        host.push = 1
        host.repo.pulls[1].threads = 1
        host.incomplete = 2
        host.move_base = 3
        await poll.cycle()
        for n in (1, 2, 3):
            assert await poll.event(n) == await poll.verdict(n, pinned=True) == "REFUSE"
        host.incomplete = host.move_base = 0
        host.repo.pulls[1].threads = 0
        await poll.cycle()
        for n in (1, 2, 3):
            assert await poll.event(n) == "MERGE"


async def test_default_rotation(tmp_path: Path) -> None:
    host = Host(2)
    async with rig(tmp_path, host, scale=False) as poll:
        await poll.cycle()
        await poll.cycle()
        assert host.individual == {1, 2}
        assert all(code != 304 for _, code, _, _ in host.trace)
        assert await poll.verdict(1, pinned=True) == "MERGE"
        assert poll.ledger.github_poll is None
        assert poll.budget.floor.resolve(5000) == 1000
        host.repo.add(*(Pull(n) for n in range(3, 19)))
        await poll.cycle()
        assert len(host.individual) == 17
        deferred = set(host.repo.pulls) - host.individual
        result = await poll.ledger.merge_gate("clerk", 1)
        assert result.reasons[0].code == "detail_capacity_exceeded"
        await poll.cycle()
        assert deferred <= host.individual


async def test_reject_unsolicited_304() -> None:
    enterprise = GitHubEnterprise(ORIGIN)
    fetcher = PullRequestFetcher(REST, REPO, enterprise=enterprise, scale_mode=True)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(304))
    ) as client:
        with pytest.raises(GitHubUnavailable):
            await fetcher.fetch(client, "fixture", None)


async def test_deferred_work_resumes_from_attempts_and_obeys_saved_holds(tmp_path: Path) -> None:
    host = Host(8)
    host.remaining = 1050
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        first = host.individual.copy()
        assert first
        assert host.remaining == 1000
        report = poll.ledger.github_poll
        assert report is not None
        assert 0 < report["completed"] < 8
        assert report["completed"] + report["deferred"] == 8
        assert await poll.details.cooling_down()
        assert not await poll.details.forced_poll(poll.client, ())
        # A held gate may read, but even its next request must keep the reserve.
        host.remaining = 251
        await poll.cycle()
        assert host.remaining >= 250
    async with rig(tmp_path, host) as restarted:
        await restarted.cycle()
        assert not host.trace
        assert restarted.ledger.github_poll is not None
        assert restarted.ledger.github_poll["deferred"] == 8
        host.clock.advance(602)
        host.remaining = 10000
        await restarted.cycle()
        assert host.trace[0][1] == 200
        assert host.repo.thread_reads[-8] not in first
        assert restarted.ledger.github_poll["completed"] == 8


async def test_cooldown_and_unknown_cost(tmp_path: Path) -> None:
    host = Host(3)
    host.repo.pulls[1].unreadable = "rate-limited"
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        assert host.trace[-1][1] == 429
        assert poll.ledger.github_poll is not None
        assert poll.ledger.github_poll["by_caller"]["cycle"]["unknown_graphql"] == 1
        host.repo.pulls[1].unreadable = ""
        await poll.cycle()
        assert not host.trace
        assert not await poll.details.forced_poll(poll.client, ())
        host.clock.advance(21)
        await poll.cycle()
        assert host.repo.thread_reads[-3:] == [2, 3, 1]
        assert await poll.verdict(1, pinned=True) == "MERGE"


async def test_page_boundaries_and_missing_validators() -> None:
    host = Host(100)
    enterprise = GitHubEnterprise(ORIGIN)
    fetcher = PullRequestFetcher(REST, REPO, enterprise=enterprise, scale_mode=True)
    async with httpx.AsyncClient(transport=httpx.MockTransport(host.handle)) as client:
        assert len(await fetcher.fetch(client, "fixture", None)) == 100
        host.repo.add(Pull(101))
        assert len(await fetcher.fetch(client, "fixture", None)) == 101
        assert host.trace[-3][1] == 304
        host.validator = False
        host.repo.pulls[1].head_version += 1
        await fetcher.fetch(client, "fixture", None)
        host.trace.clear()
        await fetcher.fetch(client, "fixture", None)
        assert host.trace[0][1] == 200


async def test_signed_burst_stops_at_floor_and_poll_covers_lost_hint(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    clock = Clock()
    receiver, queues = await receiver_for({"demo": SECRET}, {"demo": REPO}, clock=clock)
    queue = queues["demo"]
    host = Host(3)
    caplog.set_level(logging.INFO, logger="plotroom.github")
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        for index in range(20):
            body = pull_event(1 + index % 2, REPO)
            delivery = Delivery(
                body, signature=sign(body), delivery=f"00000000-0000-0000-0000-{index:012d}"
            )
            assert (await delivery.to(receiver)).status == 202
        clock.t += 2
        batch = queue.take()
        assert batch
        assert len(batch) == 2
        host.trace.clear()
        allowance = ForcedAllowance(queue, poll.budget, clock.t + 1)
        host.remaining = poll.budget.remaining = 1001
        with poll.budget.calling("webhook"), poll.budget.admitting(allowance):
            assert await poll.details.forced_poll(poll.client, batch)
        assert len(host.trace) == 1
        assert host.remaining == 1000
        clock.t += 1
        with pytest.raises(ForcedReadStopped, match="due"):
            allowance.admit()
        # No delivery for PR 3. A later scheduled pass must find the change.
        host.repo.pulls[3].checks = ("failure", "success")
        host.clock.advance(605)
        host.remaining = 10000
        await poll.cycle()
        assert await poll.event(3) == "REFUSE"
        _, github, _, _, _ = await poll.ledger.snapshot_summary("orchestrator")
        report = render_snapshot("fixture", 0, [], {}, 4096, github=github)["github"]["poll"]
        assert report["by_caller"]["webhook"]["requests"] == 1
        assert report["by_caller"]["cycle"]["requests"] == len(host.trace)
        assert str(report) in caplog.text


async def test_stale_and_moved_pins_refuse(tmp_path: Path) -> None:
    host = Host(2)
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        host.clock.advance(121)
        assert await poll.verdict(1, pinned=True) == "REFUSE"
        await poll.cycle()
        assert await poll.verdict(1, pinned=True) == "MERGE"
        old = host.repo.pulls[1].head
        host.push = 1
        result = await poll.ledger.merge_gate("clerk", 1, expected_head_sha=old)
        assert result.verdict == "REFUSE"


async def test_last_full_page_without_next_including_mixed_304() -> None:
    host = Host(200)
    enterprise = GitHubEnterprise(ORIGIN)
    fetcher = PullRequestFetcher(REST, REPO, enterprise=enterprise, scale_mode=True)
    contradictory = False

    def reply(request: httpx.Request) -> httpx.Response:
        response = host.handle(request)
        page = int(request.url.params["page"])
        assert page <= 2
        if page == 1:
            link = f"<{REST}/repos/{REPO}/pulls?page=2>"
            response.headers["Link"] = f'{link}; rel="next", {link}; rel="last"'
        elif contradictory:
            response.headers["Link"] = f'<{REST}/repos/{REPO}/pulls?page=3>; rel="next"'
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        assert len(await fetcher.fetch(client, "fixture", None)) == 200
        host.repo.pulls[1].head_version += 1
        assert len(await fetcher.fetch(client, "fixture", None)) == 200
        assert [code for _, code, _, _ in host.trace[-3:]] == [200, 304, 304]
        contradictory = True
        with pytest.raises(GitHubUnavailable):
            await fetcher.fetch(client, "fixture", None)


@pytest.mark.parametrize("tag", ["*", "W/*", '"one", "two"', "invalid", '"a b"'])
async def test_invalid_list_etag_never_sent(tag: str) -> None:
    host = Host(1)
    enterprise = GitHubEnterprise(ORIGIN)
    fetcher = PullRequestFetcher(REST, REPO, enterprise=enterprise, scale_mode=True)

    def reply(request: httpx.Request) -> httpx.Response:
        assert "If-None-Match" not in request.headers
        response = host.handle(request)
        response.headers["ETag"] = tag
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        await fetcher.fetch(client, "fixture", None)
        await fetcher.fetch(client, "fixture", None)


class Attempts(Host):
    def summary(self, pull: Pull) -> Row:
        row = super().summary(pull)
        suite = row["commits"]["nodes"][0]["commit"]["checkSuites"]["nodes"][0]
        checks = suite["checkRuns"]["nodes"]
        checks[1]["name"] = checks[0]["name"]
        if pull.number == 1:
            checks[0]["conclusion"], checks[1]["conclusion"] = (
                checks[1]["conclusion"],
                checks[0]["conclusion"],
            )
        if pull.number == 2:
            suite["app"]["databaseId"] = 42
        if pull.number == 3:
            checks[0]["id"] = None
        return row

    def handle(self, request: httpx.Request) -> httpx.Response:
        response = super().handle(request)
        if request.url.path.endswith("/check-runs"):
            data = response.json()
            checks = data["check_runs"]
            if checks:
                checks[1]["name"] = checks[0]["name"]
                return httpx.Response(200, json=data)
        return response


async def test_same_named_attempts_need_matching_outcomes_and_app(tmp_path: Path) -> None:
    host = Attempts(4)
    for p in host.repo.pulls.values():
        p.checks = ("failure", "success", "success")
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        for n in (1, 2, 3):
            assert await poll.verdict(n, pinned=True) == await poll.event(n) == "REFUSE"
        assert await poll.event(4) == "MERGE"


async def test_labels_and_status_publishers_are_independent_evidence(tmp_path: Path) -> None:
    class Publishers(Host):
        def summary(self, pull: Pull) -> Row:
            row = super().summary(pull)
            if pull.number == 1:
                row["timelineItems"]["nodes"][0]["actor"]["login"] = "different"
            if pull.number == 2:
                row["timelineItems"]["nodes"][0]["id"] = "different"
            if pull.number == 3:
                row["commits"]["nodes"][0]["commit"]["status"]["contexts"][0]["creator"][
                    "databaseId"
                ] = 77
            return row

    host = Publishers(4)
    for p in host.repo.pulls.values():
        p.labels = {"approved": "maintainer"}
        host.repo.statuses[p.head] = [
            {
                "context": "test",
                "creator": {"id": 3},
                "state": "success",
                "id": 45,
                "url": f"{REST}/repos/{REPO}/statuses/{p.head}",
            }
        ]
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        for n in (1, 2, 3):
            assert await poll.event(n) == "REFUSE"
        assert await poll.event(4) == "MERGE"
        await poll.cycle()
        assert 4 not in host.individual


async def test_shared_head_siblings_survive_one_changed_review(tmp_path: Path) -> None:
    host = Host(2)
    host.repo.pulls[1].head_version = 100
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        host.repo.pulls[1].threads = 1
        await poll.cycle()
        assert await poll.event(2) == "MERGE"
        assert await poll.event(1) == "REFUSE"
        await poll.cycle()
        assert not host.individual


class PartialHost(Host):
    def __init__(self, count: int, failed: set[int]) -> None:
        super().__init__(count)
        self.failed = failed
        self.silent = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        response = super().handle(request)
        if request.method == "POST" and "ScalePulls" in json.loads(request.content)["query"]:
            doc = response.json()
            repo = doc["data"]["repository"]
            for n in self.failed:
                if (alias := f"p{n}") in repo:
                    if self.silent:
                        del repo[alias]["reviews"]
                    else:
                        doc.setdefault("errors", []).append(
                            {"message": "synthetic", "path": ["repository", alias, "reviews"]}
                        )
            return httpx.Response(200, json=doc)
        return response


FIELD_FAILURE = {"GraphQL scale pulls": "GraphQL field unavailable"}


async def test_alias_error_affects_one_pr(tmp_path: Path) -> None:
    host = PartialHost(150, {1})
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        assert await poll.event(1) == "REFUSE"
        assert await poll.event(150) == "MERGE"
        caps = poll.details.api.capabilities
        assert caps
        assert caps.report()["failures"] == FIELD_FAILURE
        for n in range(513):
            caps.failure("logs", "endpoint unavailable", str(n))
        assert caps.report()["failures"]["GraphQL scale pulls"] == "GraphQL field unavailable"
        for n in range(513):
            caps.observe("logs", httpx.Response(302), scope=str(n))
        host.silent = True
        await poll.cycle()
        assert caps.report()["failures"] == FIELD_FAILURE
        assert await poll.event(1) == "REFUSE"
        assert await poll.event(2) == "MERGE"


@pytest.mark.parametrize("first", [1, 2])
async def test_alias_recovery_after_regrouping(tmp_path: Path, first: int) -> None:
    host = PartialHost(11, {1, 2})
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        caps = poll.details.api.capabilities
        assert caps
        assert caps.report()["failures"] == FIELD_FAILURE
        host.failed.remove(first)
        scale = poll.details.scale
        assert scale
        # Retry only the recovered PR, without its original neighbors.
        await scale.prepare(poll.client, "fixture", None, frozenset({str(first)}))
        assert caps.report()["failures"] == FIELD_FAILURE
        host.silent = True
        await poll.cycle()
        assert await poll.event(first) == "MERGE"
        assert await poll.event(3 - first) == "REFUSE"
        assert caps.report()["failures"] == FIELD_FAILURE
        host.failed.clear()
        await poll.cycle()
        assert caps.report()["failures"] == {}
        assert await poll.event(3 - first) == "MERGE"


@pytest.mark.parametrize(
    "reply",
    [{"errors": [{"message": "synthetic"}]}, {"data": None}, {"errors": None}, {"errors": [None]}],
)
async def test_unscoped_summary_failure_needs_whole_batch_to_recover(
    tmp_path: Path, reply: Row
) -> None:
    async with rig(tmp_path, Host(2)) as poll:
        await poll.cycle()
        scale = poll.details.scale
        caps = poll.details.api.capabilities
        assert scale
        assert caps

        def respond(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={**poll.host.handle(request).json(), **reply})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            await scale.prepare(client, "fixture", None, None)
        assert not scale.before
        assert caps.report()["failures"] == FIELD_FAILURE
        await scale.prepare(poll.client, "fixture", None, frozenset({"2"}))
        assert caps.report()["failures"] == FIELD_FAILURE
        await scale.prepare(poll.client, "fixture", None, frozenset({"1"}))
        assert caps.report()["failures"] == {}


@pytest.mark.parametrize("mode", ["oversize", "invalid_json", "other_repository"])
async def test_unusable_reply_is_not_a_missing_field(
    tmp_path: Path, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with rig(tmp_path, Host(2)) as poll:
        await poll.cycle()
        scale = poll.details.scale
        caps = poll.details.api.capabilities
        assert scale
        assert caps
        if mode == "oversize":
            monkeypatch.setattr("plotroom.adapters.github.read.MAX_RESPONSE", 1)

        def respond(request: httpx.Request) -> httpx.Response:
            if mode == "invalid_json":
                return httpx.Response(200, content=b"{")
            data = poll.host.handle(request).json()
            if mode == "other_repository":
                data["data"]["repository"]["nameWithOwner"] = "fixture/other"
            return httpx.Response(200, json=data)

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            await scale.prepare(client, "fixture", None, None)
        assert not scale.before
        assert caps.report()["failures"] == {}


async def test_scale_diagnostics_follow_open_pulls(tmp_path: Path) -> None:
    class Threads(Host):
        def summary(self, pull: Pull) -> Row:
            row = super().summary(pull)
            if pull.number == 1:
                del row["reviewThreads"]["nodes"][0]["path"]
            return row

    host = Threads(2)
    host.repo.pulls[1].threads = 1
    host.incomplete = 2
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        caps = poll.details.api.capabilities
        assert caps
        assert caps.failed_summaries == {1, 2}
        caps.observe("GraphQL scale pulls", httpx.Response(403), graphql=True)
        assert caps.report()["failures"]["GraphQL scale pulls"] == (
            "authentication, GraphQL field unavailable"
        )
        host.incomplete = 0
        await poll.cycle()
        assert caps.report()["failures"] == FIELD_FAILURE
        host.clock.advance(2)
        host.repo.pulls[1].closed = True
        await poll.cycle()
        assert caps.report()["failures"] == {}
        assert await poll.event(2) == "MERGE"


async def test_concurrent_wake_waits_for_last_rest_header(tmp_path: Path) -> None:
    clock = Clock()
    _, queues = await receiver_for({"demo": SECRET}, {"demo": REPO}, clock=clock)
    host = Host(1)
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        host.trace.clear()
        host.remaining = poll.budget.remaining = 1001
        started = asyncio.Event()
        release = asyncio.Event()

        async def respond(request: httpx.Request) -> httpx.Response:
            started.set()
            await release.wait()
            return host.handle(request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:

            async def read() -> None:
                await poll.details.api.get(client, "fixture", "")

            first = asyncio.create_task(read())
            await started.wait()
            with poll.budget.admitting(ForcedAllowance(queues["demo"], poll.budget, clock.t + 2)):
                second = asyncio.create_task(read())
                await asyncio.sleep(0)
                release.set()
                await first
                with pytest.raises(ForcedReadStopped, match="floor"):
                    await second
        assert len(host.trace) == 1
        assert host.remaining == 1000


async def test_summary_cooldown_preserves_validated_prefix_and_rotates(tmp_path: Path) -> None:
    class Limited(Host):
        stop = False
        starts: list[int] = []

        def handle(self, request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and "ScalePulls" in json.loads(request.content)["query"]:
                first = int(
                    re.findall(r"p(\d+): pullRequest", json.loads(request.content)["query"])[0]
                )
                self.starts.append(first)
                if self.stop and first == 11:
                    self.stop = False
                    return httpx.Response(429, headers={"Retry-After": "20"})
            return super().handle(request)

    host = Limited(11)
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        host.stop = True
        await poll.cycle()
        assert poll.ledger.github_poll is not None
        assert poll.ledger.github_poll["completed"] == 10
        host.clock.advance(21)
        host.starts.clear()
        await poll.cycle()
        assert host.starts[0] == 11
        assert not host.individual
        assert await poll.event(11) == "MERGE"


async def test_stable_nondefault_target_reuses_detail_and_keeps_refusal(tmp_path: Path) -> None:
    class Other(Pull):
        def row(self) -> Row:
            row = super().row()
            row["base"]["ref"] = "other"
            return row

    class Nondefault(Host):
        def summary(self, pull: Pull) -> Row:
            return {**super().summary(pull), "baseRefName": "other"}

    host = Nondefault(0)
    host.repo.add(Other(1))
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        await poll.cycle()
        assert not host.individual
        assert await poll.event(1) == await poll.verdict(1, pinned=True) == "REFUSE"


async def test_report_red_main_when_budget_stops_detail_pass(tmp_path: Path) -> None:
    host = Host(3)
    host.repo.runs = [Run(20, "failure", MAIN, NOW)]
    host.remaining = 1013
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        assert host.remaining == 1000
        assert await poll.ledger.run("system", lambda uow: uow.active_item_subjects("main_red"))
        assert not any(path.endswith("/logs") for path, *_ in host.trace)


async def test_kodus_reuses_corroborated_review(tmp_path: Path) -> None:
    class Reviews(Host):
        missing = ""

        def summary(self, pull: Pull) -> Row:
            row = super().summary(pull)
            [review] = self.repo.review_runs[pull.head]
            suites = row["commits"]["nodes"][0]["commit"]["checkSuites"]
            related = {
                "id": "pull",
                "number": pull.number,
                "headRefOid": pull.head,
                "databaseId": pull.row()["id"],
                "repository": {"databaseId": 55},
                "headRepository": {"databaseId": 55},
            }
            suites["nodes"].append(
                {
                    "id": "kodus",
                    "app": {"databaseId": APP.app_id, "slug": APP.app_slug},
                    "matchingPullRequests": connection([related]),
                    "checkRuns": connection(
                        [
                            {
                                "id": str(review["id"]),
                                "status": "COMPLETED",
                                "conclusion": "SUCCESS",
                                "name": review["name"],
                                "startedAt": review["started_at"],
                                "completedAt": review["completed_at"],
                                "summary": review["output"]["summary"],
                            }
                        ]
                    ),
                }
            )
            suites["totalCount"] += 1
            suite = suites["nodes"][-1]
            run = suite["checkRuns"]["nodes"][0]
            if self.missing == "matchingPullRequests":
                del suite[self.missing]
            elif self.missing == "malformed":
                run["completedAt"] = "invalid"
            elif self.missing:
                del run[self.missing]
            return row

    host = Reviews(1)
    pull = host.repo.pulls[1]
    review = check(pull, pull.head)
    host.repo.review_runs[pull.head] = [review]
    async with rig(tmp_path, host, kodus=True) as poll:
        await poll.cycle()
        await poll.cycle()
        assert not host.individual
        assert await poll.event(1) == "MERGE"
        caps = poll.details.api.capabilities
        assert caps
        for field in ("matchingPullRequests", "startedAt", "completedAt", "summary", "malformed"):
            host.missing = field
            await poll.cycle()
            assert caps.report()["failures"] == FIELD_FAILURE
            assert await poll.event(1) == "REFUSE"
        host.missing = ""
        review["output"]["summary"] = "Review restarted"
        await poll.cycle()
        assert host.individual == {1}
        assert caps.report()["failures"] == {}
        assert await poll.event(1) == "REFUSE"


async def test_current_comparison_with_a_lagging_pr_base(tmp_path: Path) -> None:
    host = Host(2)
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        # The PR still reports its previous base. The default branch and CI moved.
        new_tip = "d" * 40
        host.repo.main_head = new_tip
        host.repo.runs = [Run(21, "success", new_tip, NOW)]
        await poll.cycle()
        assert host.individual == {1, 2}
        assert await poll.event(1) == "MERGE"
        assert await poll.verdict(1, pinned=True) == "MERGE"
        await poll.cycle()
        assert not host.individual
        assert await poll.event(1) == "MERGE"
        # New main evidence must still surface conflicts and permit branch updates.
        host.repo.main_head = "e" * 40
        host.repo.runs = [Run(22, "success", host.repo.main_head, NOW)]
        host.repo.main_paths = ("feature.py",)
        await poll.cycle()
        assert await poll.event(1) == "REFUSE"


@pytest.mark.parametrize("creator", [None, {}, {"databaseId": None}])
async def test_status_without_graphql_creator_requires_rest_corroboration(
    tmp_path: Path, creator: Row | None
) -> None:
    class MissingPublisher(Host):
        def summary(self, pull: Pull) -> Row:
            row = super().summary(pull)
            status = row["commits"]["nodes"][0]["commit"]["status"]["contexts"][0]
            status["creator"] = creator
            if pull.number == 2:
                status["state"] = "FAILURE"
            return row

    host = MissingPublisher(4)
    for pull in host.repo.pulls.values():
        host.repo.statuses[pull.head] = [
            {
                "context": "legacy",
                "state": "success",
                "creator": {"id": 4} if pull.number != 3 else None,
                "id": 43,
                "node_id": "43" if pull.number != 4 else "44",
                "url": f"{REST}/repos/{REPO}/statuses/{pull.head}",
            }
        ]
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        assert await poll.event(1) == "MERGE"
        assert await poll.verdict(1, pinned=True) == "MERGE"
        assert await poll.event(2) == "REFUSE"
        assert await poll.event(3) == "REFUSE"
        assert await poll.event(4) == "REFUSE"
        await poll.cycle()
        assert 1 not in host.individual
