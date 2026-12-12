"""A webhook-woken read of main opens and clears ``main_red`` (backlog 86, #494)."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from plotroom.adapters import github as github_module
from plotroom.adapters.github import GitHubPoller, LocalGitHubCredential, PullRequestFetcher
from plotroom.adapters.github import details as details_module
from plotroom.adapters.github import job_logs as job_logs_module
from plotroom.adapters.github.wake import (
    ABSORBED,
    ALL_REQUESTS,
    ALL_STARTS,
    CHECKS,
    DROPPED,
    MAIN,
    MAIN_REQUESTS,
    MAX_PENDING,
    MAX_REQUESTS,
    MAX_STARTS,
    PULL,
    QUEUED,
    REPOSITORY_WIDE,
    ROLLING_SECONDS,
    ForcedAllowance,
    ForcedReadStopped,
    WakeQueue,
    WakeTarget,
    reading_main_ci,
)
from plotroom.adapters.github.wake import MAIN_CI as MAIN_CI_KIND
from plotroom.core.events import NewEvent
from plotroom.core.github import DETAILS
from plotroom.core.github_projection import MAIN as MAIN_RESOURCE
from plotroom.core.github_projection import MAIN_CI, TIP_FIRST_SEEN
from plotroom.core.main_red import MAIN_RED, MAIN_RED_REPORTED
from plotroom.core.merge_flakes import MAIN_FLAKE_EVENT
from plotroom.core.merge_gate import GatePolicy
from test_github_details import FIRST, MAIN_SHA, NOW, Fixture
from test_github_rate_floor import API, FLOOR, REPO, Rig, rig
from test_github_webhooks import SECRET, Allow, Clock, Delivery, receiver_for, sign

POLICY = GatePolicy(1, ci_workflow="ci.yml")
CI_WAKE = WakeTarget(MAIN_CI_KIND)
MAIN_WAKE = WakeTarget(MAIN)
OLD_TIP = "4" * 40
NEW_TIP = "5" * 40


def run_wake(sha: str = MAIN_SHA) -> frozenset[WakeTarget]:
    """What a main ``workflow_run`` at this commit asks for."""
    return frozenset({CI_WAKE, MAIN_WAKE, WakeTarget(CHECKS, sha)})


RUN_WAKE = run_wake()
LOG_HOST = "https://results-receiver.actions.githubusercontent.com"


class Main(Fixture):
    """The detail fixture, with a configured CI workflow on its default branch."""

    def __init__(self) -> None:
        super().__init__()
        self.runs: list[dict[str, Any]] = [self.run(100, "success")]
        self.before: Callable[[str], None] = lambda _: None  # sees each path first
        self.tip = MAIN_SHA
        self.ci_status = 200

    @staticmethod
    def run(number: int, conclusion: str | None, sha: str = MAIN_SHA) -> dict[str, Any]:
        return {
            "id": number,
            "name": "ci",
            "status": "completed" if conclusion else "in_progress",
            "conclusion": conclusion,
            "head_sha": sha,
            "head_branch": "trunk",
            "event": "push",
            "run_attempt": 1,
            "workflow_id": 5,
            "created_at": NOW,
            "repository": {"full_name": REPO},
            "head_repository": {"full_name": REPO},
        }

    def finish(self, number: int, conclusion: str, sha: str = MAIN_SHA) -> None:
        self.runs.insert(0, self.run(number, conclusion, sha))

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix(f"/repos/{REPO}")
        self.before(path)
        if path == "/branches/trunk":
            return httpx.Response(200, json={"commit": {"sha": self.tip}})
        if path == "/actions/workflows/ci.yml/runs" and self.ci_status != 200:
            return httpx.Response(self.ci_status)
        if path in ("/actions/workflows/ci.yml/runs", "/actions/runs"):
            wanted = request.url.params.get("head_sha")
            runs = [run for run in self.runs if wanted in (None, run["head_sha"])]
            return httpx.Response(200, json={"workflow_runs": runs, "total_count": len(runs)})
        if path.startswith("/actions/runs/") and path.endswith("/jobs"):
            number = int(path.split("/")[3])
            conclusion = next(run["conclusion"] for run in self.runs if run["id"] == number)
            job = {
                "id": number + 1000,
                "name": "tests",
                "status": "completed" if conclusion else "in_progress",
                "conclusion": conclusion,
                "check_run_url": f"{API}/repos/{REPO}/check-runs/{number + 2000}",
            }
            return httpx.Response(200, json={"jobs": [job], "total_count": 1})
        if path.startswith("/commits/") and path.endswith("/check-runs"):
            sha = path.split("/")[2]
            checks = [
                {
                    "id": run["id"] + 2000,
                    "name": "tests",
                    "status": "completed",
                    "conclusion": "failure",
                    "output": {"annotations_count": 1},
                }
                for run in self.runs
                if run["head_sha"] == sha and run["conclusion"] == "failure"
            ]
            if checks or sha in (OLD_TIP, NEW_TIP):
                return httpx.Response(200, json={"check_runs": checks, "total_count": len(checks)})
        if path.startswith("/check-runs/") and path.endswith("/annotations"):
            row = {
                "annotation_level": "failure",
                "path": "tests/test_x.py",
                "title": "test_x::test_y",
                "message": "assert 1 == 2",
            }
            return httpx.Response(200, json=[row])
        if path.startswith("/actions/jobs/") and path.endswith("/logs"):
            return httpx.Response(302, headers={"Location": f"{LOG_HOST}/log"})
        return super().handle(request)


@asynccontextmanager
async def main_rig(
    directory: Path, policy: GatePolicy = POLICY
) -> AsyncGenerator[tuple[Rig, Main]]:
    """A project whose first scheduled cycle has run, with main green."""
    async with rig(directory, 4000, policy=policy) as r:
        github = Main()
        r.provider.fixture = github
        await r.poller.poll(r.client)
        await r.details.poll(r.client)
        assert await red(r) == []
        yield r, github


async def red(r: Rig) -> list[Any]:
    _, rows = await r.ledger.read_next("orchestrator", 0, 50)
    return [row for row in rows if row.kind == MAIN_RED]


async def reported(r: Rig) -> int:
    events = await r.ledger.events_after(0, 1000)
    return sum(event.kind == MAIN_RED_REPORTED for event in events)


async def scheduled_poll(r: Rig) -> None:
    await r.poller.poll(r.client)
    await r.details.poll(r.client)


def count_reports(monkeypatch: pytest.MonkeyPatch) -> list[None]:
    """Each run of the report step's one write."""
    calls: list[None] = []
    real = details_module.report_red_main

    async def counted(*args: Any) -> None:
        calls.append(None)
        await real(*args)

    monkeypatch.setattr(details_module, "report_red_main", counted)
    return calls


# --- from a signed delivery to the item, through the poller's rest ---------------------------


def workflow_run(conclusion: str) -> tuple[str, dict[str, Any]]:
    run = {"head_sha": MAIN_SHA, "head_branch": "trunk", "conclusion": conclusion}
    return "workflow_run", {"action": "completed", "workflow_run": run}


def check_run(sha: str) -> tuple[str, dict[str, Any]]:
    return "check_run", {"action": "completed", "check_run": {"head_sha": sha}}


@dataclass
class Rest:
    """The poller's wait between two scheduled cycles, on a clock the test owns."""

    r: Rig
    clock: Clock = field(default_factory=Clock)
    spent: int = 0  # ordinary requests already used when the rest begins
    opened: list[float] = field(default_factory=lambda: list[float]())  # seconds of rest
    closed: list[float] = field(default_factory=lambda: list[float]())
    requests: list[float] = field(default_factory=lambda: list[float]())

    async def run(
        self,
        monkeypatch: pytest.MonkeyPatch,
        seconds: float,
        deliveries: Iterable[tuple[float, Callable[[], tuple[str, dict[str, Any]]]]],
    ) -> None:
        r = self.r
        receiver, queues = await receiver_for(
            {"p": SECRET}, {"p": "fixture/repo"}, clock=self.clock
        )
        queue = queues["p"]
        assert all(queue.admit_request() for _ in range(self.spent))
        poller = GitHubPoller(
            r.ledger,
            r.clock,
            REPO,
            LocalGitHubCredential("TOKEN", {"TOKEN": "fixture"}, None),
            PullRequestFetcher(API, REPO, r.budget),
            300,
            r.budget,
            queue,
        )
        assert await poller.poll(r.client)  # the first full walk, before any woken poll
        await poller._refresh_default_branch()  # pyright: ignore[reportPrivateUsage]
        begun = self.clock.t
        waiting = sorted(deliveries, key=lambda entry: entry[0])
        served = r.provider.fixture.handle

        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(self.clock.t)
            return served(request)

        async def wait(_: asyncio.Event, delay: float) -> None:
            assert delay > 0  # the queue never says "now" for a batch it will not hand out
            items = await red(r)
            if items and len(self.opened) == len(self.closed):
                self.opened.append(self.clock.t - begun)
            elif not items and len(self.opened) > len(self.closed):
                self.closed.append(self.clock.t - begun)
            until = self.clock.t + delay
            if waiting and begun + waiting[0][0] < until:
                until = max(self.clock.t, begun + waiting[0][0])
            r.clock.advance(until - self.clock.t)
            self.clock.t = until
            while waiting and begun + waiting[0][0] <= self.clock.t:
                event, fields = waiting.pop(0)[1]()
                body = json.dumps({"repository": {"full_name": "Fixture/Repo"}, **fields}).encode()
                delivery = Delivery(
                    body, event=event, signature=sign(body), delivery=str(uuid.uuid4())
                )
                assert (await delivery.to(receiver)).status == 202

        monkeypatch.setattr(github_module, "_wait", wait)
        monkeypatch.setattr(r.provider.fixture, "handle", handle)
        await poller._rest(r.client, seconds, r.details.forced_poll)  # pyright: ignore[reportPrivateUsage]
        assert waiting == []

    def busiest_minute(self) -> int:
        return max(
            sum(start <= at < start + ROLLING_SECONDS for at in self.requests)
            for start in self.requests
        )


async def test_a_failed_run_on_main_opens_the_item_and_a_passing_one_clears_it_between_polls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with main_rig(tmp_path) as (r, github):

        def fails() -> tuple[str, dict[str, Any]]:
            github.finish(101, "failure")
            return workflow_run("failure")

        def passes() -> tuple[str, dict[str, Any]]:
            github.finish(102, "success")
            return workflow_run("success")

        rest = Rest(r)
        await rest.run(monkeypatch, 290, [(10, fails), (100, passes)])
        # No scheduled cycle ran: each follows its delivery by the one-second window.
        assert rest.opened == [pytest.approx(11)]
        assert rest.closed == [pytest.approx(101)]
        assert await red(r) == []


async def test_the_woken_item_names_the_failure_and_the_scheduled_poll_adds_the_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def tail(*_: object) -> tuple[bytes, int]:
        return b"FAILED tests/test_x.py::test_y\nassert 1 == 2", 44

    monkeypatch.setattr(job_logs_module, "download_tail", tail)
    async with main_rig(tmp_path) as (r, github):
        github.finish(101, "failure")
        before = len(r.provider.paths)
        assert await r.details.forced_poll(r.client, RUN_WAKE)
        assert not any(path.endswith("/logs") for path in r.provider.paths[before:])
        [woken] = await red(r)
        assert woken.subject_ref == "101/1"
        [job] = woken.context["jobs"]
        assert job["log_kept"] is False
        assert [entry["test"] for entry in job["tests"]] == ["test_x::test_y"]
        await scheduled_poll(r)
        [item] = await red(r)
        assert item.id == woken.id
        assert item.context["jobs"][0]["log_kept"] is True
        assert await reported(r) == 1


async def test_a_wake_does_not_reopen_an_acknowledged_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def tail(*_: object) -> tuple[bytes, int]:
        return b"FAILED tests/test_x.py::test_y\nassert 1 == 2", 44

    monkeypatch.setattr(job_logs_module, "download_tail", tail)
    async with main_rig(tmp_path) as (r, github):
        github.finish(101, "failure")
        await r.details.forced_poll(r.client, RUN_WAKE)
        [item] = await red(r)
        await r.ledger.execute("orchestrator", "ack", "ack-main-red", {"item": item.id})
        for again in (r.details.forced_poll(r.client, RUN_WAKE), scheduled_poll(r)):
            await again  # the scheduled poll also adds the job's log
            assert [row for row in await red(r) if row.state == "open"] == []
        assert await reported(r) == 1


async def test_a_wake_does_not_report_a_proven_flake(tmp_path: Path) -> None:
    async with main_rig(tmp_path) as (r, github):
        github.finish(101, "failure")
        proof = {"repository": REPO, "head_sha": MAIN_SHA, "check_id": 2101}
        await r.ledger.run(
            "system",
            lambda uow: uow.append(
                NewEvent("core", MAIN_FLAKE_EVENT, f"{REPO}:{MAIN_SHA}:2101", proof)
            ),
        )
        await r.details.forced_poll(r.client, RUN_WAKE)
        ci = await r.ledger.github_resource(REPO, MAIN_CI)
        assert ci is not None
        assert ci.records[0].key == "101/1"
        assert await red(r) == []


async def test_a_run_that_ends_during_a_scheduled_cycle_is_reported_by_its_own_wake(
    tmp_path: Path,
) -> None:
    async with main_rig(tmp_path) as (r, github):

        def ends(path: str) -> None:
            if path == "/issues" and len(github.runs) == 1:
                github.finish(101, "failure")

        github.before = ends
        await scheduled_poll(r)
        # The cycle read main's CI before the run ended, and reports what it read.
        assert len(github.runs) == 2
        assert await red(r) == []
        await r.details.forced_poll(r.client, RUN_WAKE)
        assert [item.subject_ref for item in await red(r)] == ["101/1"]


# --- a burst of other deliveries --------------------------------------------------------------


async def test_a_burst_of_check_runs_does_not_hide_a_red_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with main_rig(tmp_path) as (r, github):

        def check(n: int) -> Callable[[], tuple[str, dict[str, Any]]]:
            return lambda: check_run(f"{n:040x}")  # a head no pull request has

        def fails() -> tuple[str, dict[str, Any]]:
            github.finish(101, "failure")
            return workflow_run("failure")

        # Three deliveries a second, before and after main's, for the whole rest.
        burst = [(n / 3, check(n + 1)) for n in range(3 * 110)]
        rest = Rest(r)
        await rest.run(monkeypatch, 120, [*burst, (20.5, fails)])
        used = sum(at < rest.clock.t - 120 + 20.5 for at in rest.requests)
        assert used == MAX_REQUESTS  # the burst had spent all it may when main's run ended
        assert len(rest.opened) == 1
        assert rest.opened[0] <= 20.5 + 2
        assert rest.busiest_minute() <= ALL_REQUESTS


def test_a_project_without_a_ci_workflow_queues_no_read_of_it() -> None:
    queue = WakeQueue(now=Clock(), window=0.0, main_ci=False)
    assert all(queue.admit_request() for _ in range(MAX_REQUESTS))
    queue.offer("run", list(RUN_WAKE))
    assert queue.take() is None  # no start is spent on a batch with nothing to read
    assert queue.pending == len(RUN_WAKE) - 1


def test_a_full_queue_still_takes_the_main_hint() -> None:
    clock = Clock()
    queue = WakeQueue(now=clock)
    for n in range(MAX_PENDING):
        queue.offer(f"d{n}", [WakeTarget(CHECKS, str(n))])
    assert queue.offer("other", [WakeTarget(CHECKS, "new")]) == DROPPED
    assert queue.offer("main", list(RUN_WAKE)) == QUEUED
    assert queue.pending == MAX_PENDING + 1  # the delivery's other targets found no room
    assert queue.counters.absorbed == 0  # and nothing waiting covers them
    # What already waits is still absorbed past the limit, so a cycle cannot clear it early.
    assert queue.offer("again", [WakeTarget(CHECKS, "0")]) == ABSORBED
    clock.t += 2
    batch = queue.take()
    assert batch is not None
    assert CI_WAKE in batch
    assert MAIN_WAKE not in batch
    # The delivery was not recorded, so a redelivery brings the rest.
    assert queue.offer("main", list(RUN_WAKE)) == QUEUED
    assert queue.pending == len(RUN_WAKE)


def test_main_starts_on_its_share_while_the_others_wait() -> None:
    clock = Clock()
    queue = WakeQueue(now=clock, window=0.0)
    assert all(queue.admit_request() for _ in range(MAX_REQUESTS))
    for n in range(MAX_STARTS):
        queue.offer(f"s{n}", [WakeTarget(PULL, str(n + 1))])
        queue._ready.clear()  # pyright: ignore[reportPrivateUsage]
        queue._open.clear()  # pyright: ignore[reportPrivateUsage]
        queue.record_start()
    clock.t += 1
    queue.offer("pull", [WakeTarget(PULL, "77")])
    assert queue.take() is None
    assert queue.next_time() == pytest.approx(1060.0)
    queue.offer("run", list(RUN_WAKE))
    assert queue.next_time() == clock.t
    assert queue.take() == {CI_WAKE}  # the rest of main's read waits: it is not lost
    queue.record_start()
    assert not queue.admit_request()
    assert queue.admit_request(main_ci=True)

    # The next CI read waits until the whole share is free again, so it is not cut off.
    queue.offer("again", [CI_WAKE])
    assert queue.take() is None
    assert queue.next_time() == pytest.approx(1060.0)
    assert all(queue.admit_request(main_ci=True) for _ in range(MAIN_REQUESTS - 1))
    assert not queue.admit_request(main_ci=True)  # the hard limit
    clock.t = 1060.0
    assert queue.take() == {*RUN_WAKE, WakeTarget(PULL, "77")}


def test_main_hints_alone_stay_under_the_hard_limits() -> None:
    clock = Clock()
    queue = WakeQueue(now=clock, window=0.0)
    for n in range(ALL_STARTS):
        queue.offer(f"m{n}", [CI_WAKE])
        assert queue.take() == {CI_WAKE}
        queue.record_start()
    queue.offer("more", [CI_WAKE, WakeTarget(PULL, "1")])
    assert queue.take() is None
    admitted = 0
    while queue.admit_request(main_ci=True):
        admitted += 1
    assert admitted == ALL_REQUESTS
    assert not queue.admit_request()
    clock.t += ROLLING_SECONDS
    assert queue.take() == {CI_WAKE, WakeTarget(PULL, "1")}


async def test_the_share_for_main_still_stops_at_the_deadline_the_floor_and_a_cooldown(
    tmp_path: Path,
) -> None:
    async with rig(tmp_path, 4000) as r:
        queue = WakeQueue(now=(clock := Clock()))
        allowance = ForcedAllowance(queue, r.budget, deadline=clock.t + 10)
        with reading_main_ci():
            allowance.admit()
            r.budget.remaining = FLOOR - 1
            r.budget.reset = r.clock.now() + timedelta(hours=1)
            with pytest.raises(ForcedReadStopped, match="floor"):
                allowance.admit()
            r.budget.remaining = 4000
            r.budget.note_cooldown(r.clock.now() + timedelta(seconds=60))
            with pytest.raises(ForcedReadStopped, match="cooldown"):
                allowance.admit()
            r.clock.advance(61)
            clock.t += 10
            with pytest.raises(ForcedReadStopped, match="due"):
                allowance.admit()


# --- once per wake, and whole when cut off ----------------------------------------------------


async def test_a_repository_wide_wake_with_main_reports_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with main_rig(tmp_path) as (r, github):
        reports = count_reports(monkeypatch)
        github.finish(101, "failure")
        await r.details.forced_poll(r.client, {REPOSITORY_WIDE, *RUN_WAKE})
        assert len(reports) == 1
        assert len(await red(r)) == 1

        # Cut off after main's CI was read, the same batch still reports, and once.
        github.finish(102, "success")
        with r.budget.admitting(Allow(8)):
            await r.details.forced_poll(r.client, {REPOSITORY_WIDE, *RUN_WAKE})
        assert len(reports) == 2
        assert await red(r) == []


@pytest.mark.parametrize("status", [502, 429])
async def test_a_batch_judges_the_ci_it_read_first_and_does_not_read_it_again(
    tmp_path: Path, status: int
) -> None:
    async with main_rig(tmp_path) as (r, github):
        github.finish(101, "failure")

        def after_one_ci_read(path: str) -> None:
            if path == "/issues":
                github.ci_status = status  # a second read of main's CI would fail

        github.before = after_one_ci_read
        before = len(r.provider.paths)
        await r.details.forced_poll(r.client, {REPOSITORY_WIDE, *RUN_WAKE})
        asked = r.provider.paths[before:]
        assert asked.count("/actions/workflows/ci.yml/runs") == 1
        assert [item.subject_ref for item in await red(r)] == ["101/1"]


async def test_a_failed_run_of_an_older_commit_is_reported_once_with_its_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with main_rig(tmp_path) as (r, github):
        reports = count_reports(monkeypatch)
        # Main moved on before the older commit's run failed, so that head is nobody's now.
        github.tip = NEW_TIP
        github.finish(101, "failure", OLD_TIP)
        await r.details.forced_poll(r.client, run_wake(OLD_TIP))
        assert len(reports) == 1
        [item] = await red(r)
        assert item.context["head_sha"] == OLD_TIP
        [job] = item.context["jobs"]
        assert [entry["test"] for entry in job["tests"]] == ["test_x::test_y"]
        # The woken read asked GitHub for the tip; it did not take the stored one.
        ci = await r.ledger.github_resource(REPO, MAIN_CI)
        assert ci is not None
        assert ci.attributes["head_sha"] == NEW_TIP


async def test_a_run_whose_jobs_could_not_be_read_is_read_again_by_the_same_batch(
    tmp_path: Path,
) -> None:
    async with main_rig(tmp_path) as (r, github):
        github.finish(101, "failure")
        served = github.handle
        failed: list[None] = []

        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/actions/runs/101/attempts/1/jobs") and not failed:
                failed.append(None)
                return httpx.Response(502)
            return served(request)

        github.handle = handle  # pyright: ignore[reportAttributeAccessIssue]
        await r.details.forced_poll(r.client, {REPOSITORY_WIDE, *RUN_WAKE})
        assert failed
        assert [item.subject_ref for item in await red(r)] == ["101/1"]


async def test_a_failed_run_on_a_pull_requests_head_is_reported_with_its_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with main_rig(tmp_path) as (r, github):
        reports = count_reports(monkeypatch)
        # The run's commit is no longer the tip but still heads a pull request (4).
        github.finish(101, "failure", FIRST)
        await r.details.forced_poll(r.client, run_wake(FIRST))
        assert len(reports) == 1
        [item] = await red(r)
        assert [entry["test"] for entry in item.context["jobs"][0]["tests"]] == ["test_x::test_y"]


async def test_after_a_burst_the_rest_of_mains_read_waits_for_room(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with main_rig(tmp_path) as (r, github):

        def pushed() -> tuple[str, dict[str, Any]]:
            github.tip = NEW_TIP
            return "push", {"ref": "refs/heads/trunk"}

        rest = Rest(r, spent=MAX_REQUESTS)  # by a burst just before
        await rest.run(monkeypatch, 100, [(10, pushed)])
        main = await r.ledger.github_resource(REPO, MAIN_RESOURCE)
        assert main is not None
        assert main.attributes["head_sha"] == NEW_TIP


async def test_wherever_a_wake_is_cut_off_the_item_follows_the_stored_ci(tmp_path: Path) -> None:
    async with main_rig(tmp_path / "whole") as (r, github):
        github.finish(101, "failure")
        before = len(r.provider.paths)
        await r.details.forced_poll(r.client, RUN_WAKE)
        asked = r.provider.paths[before:]
        ci_reads = asked.index("/actions/runs") - 2  # main's CI first, then every run's read
        assert ci_reads <= MAIN_REQUESTS // 2
        await scheduled_poll(r)
        [whole] = await red(r)

    for allowed in range(len(asked)):
        async with main_rig(tmp_path / str(allowed)) as (r, github):
            stored = await r.ledger.github_resource(REPO, MAIN_CI)
            github.finish(101, "failure")
            with r.budget.admitting(Allow(allowed)):
                await r.details.forced_poll(r.client, RUN_WAKE)
            ci = await r.ledger.github_resource(REPO, MAIN_CI)
            if allowed < ci_reads:
                assert ci == stored
                assert await red(r) == []
            else:
                assert ci is not None
                assert ci.records[0].key == "101/1"
                assert [item.subject_ref for item in await red(r)] == ["101/1"]
            await scheduled_poll(r)
            [item] = await red(r)
            assert item.context == whole.context
            assert await reported(r) == 1


async def test_a_rate_limit_after_mains_ci_still_reports_and_starts_the_cooldown(
    tmp_path: Path,
) -> None:
    async with main_rig(tmp_path) as (r, github):
        github.finish(101, "failure")
        served = github.handle

        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/actions/runs"):
                return httpx.Response(429, headers={"Retry-After": "30"})
            return served(request)

        github.handle = handle  # pyright: ignore[reportAttributeAccessIssue]
        await r.details.forced_poll(r.client, RUN_WAKE)
        assert len(await red(r)) == 1
        assert await r.ledger.fetch_retry(REPO, DETAILS) is not None
        assert r.budget.cooling()


WAITS = GatePolicy(1, ci_workflow="ci.yml", wait_for_main_tip=True)


async def test_a_woken_ci_read_asks_for_the_tip_and_starts_its_grace_period(
    tmp_path: Path,
) -> None:
    async with main_rig(tmp_path, WAITS) as (r, github):
        before = await r.ledger.github_resource(REPO, MAIN_CI)
        assert before is not None
        r.clock.advance(40)
        github.tip = NEW_TIP
        await r.details.forced_poll(r.client, {CI_WAKE, MAIN_WAKE})
        ci = await r.ledger.github_resource(REPO, MAIN_CI)
        main = await r.ledger.github_resource(REPO, MAIN_RESOURCE)
        assert ci is not None
        assert main is not None
        assert ci.attributes["head_sha"] == main.attributes["head_sha"] == NEW_TIP
        assert ci.attributes[TIP_FIRST_SEEN] == main.attributes[TIP_FIRST_SEEN]
        assert ci.attributes[TIP_FIRST_SEEN] > before.attributes[TIP_FIRST_SEEN]


async def test_a_woken_ci_read_keeps_when_the_tip_was_first_seen(tmp_path: Path) -> None:
    async with main_rig(tmp_path, WAITS) as (r, github):
        first = await r.ledger.github_resource(REPO, MAIN_RESOURCE)
        assert first is not None

        async def forget(uow: Any) -> None:  # as when no CI read has succeeded since the push
            ci = await uow.github_resource(REPO, MAIN_CI, "")
            ci.attributes.pop(TIP_FIRST_SEEN)
            await uow.save_github_resource(REPO, MAIN_CI, "", ci)

        await r.ledger.run("system", forget)
        r.clock.advance(40)
        github.finish(101, "failure")
        await r.details.forced_poll(r.client, RUN_WAKE)
        ci = await r.ledger.github_resource(REPO, MAIN_CI)
        assert ci is not None
        assert ci.attributes[TIP_FIRST_SEEN] == first.attributes[TIP_FIRST_SEEN]
