"""A merge that waits for its outside-merge review is read ahead of old pull requests (#488)."""

import json
from collections.abc import AsyncGenerator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from fakes import FixedClock, MemoryStore
from plotroom.adapters.github import GitHubPoller, LocalGitHubCredential, PullRequestFetcher
from plotroom.adapters.github.details import GitHubDetailPoller
from plotroom.adapters.github.read import GitHubReadClient
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.core.catalog import build_catalog
from plotroom.core.events import format_time
from plotroom.core.github import (
    JUNIT_WAIT,
    PULL_DETAIL_ATTEMPT_PREFIX,
    REVIEW_WAIT,
    TERMINAL_PULL_DETAIL_BUDGET,
    FetchCursor,
    PullRequest,
)
from plotroom.core.ledger import Ledger
from plotroom.core.merge_gate import GatePolicy
from plotroom.core.outside_merge import PENDING_REVIEWS, REVIEW_DEADLINE, pending_numbers
from plotroom.core.unit_of_work import UnitOfWork
from plotroom.ports.store import Store
from test_github_details import API, LATER, REPO
from test_merge_audit_and_commit_reads import (
    _Versioned,  # pyright: ignore[reportPrivateUsage]
)
from test_outside_merge import outside_items, reviews

OLD = 1000  # the first old pull request's number, past those of the fixture
PAGE_SIZE = 100


class _History(_Versioned):
    """A repository with ``old`` closed pull requests beside PR #4, which is open until
    ``merged``; its check had failed by then."""

    def __init__(self, old: int) -> None:
        super().__init__("failure", record=True)
        self.old = old

    def _pull(self, number: int) -> dict[str, Any]:
        closed = datetime.fromisoformat("2026-01-01T00:00:00+00:00") + timedelta(minutes=number)
        return {
            "number": number,
            "state": "closed",
            "updated_at": format_time(closed),
            "head": {"ref": f"old-{number}", "sha": f"{number:040x}", "repo": {"full_name": REPO}},
            "base": {"ref": "trunk", "sha": "d" * 40, "repo": {"full_name": REPO}},
            "merged_at": None,
            "draft": False,
            "body": "",
            "changed_files": 0,
        }

    def _threads(self, request: httpx.Request) -> int:
        return json.loads(request.content)["variables"]["number"]

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix(f"/repos/{REPO}")
        if path == "/graphql" and (number := self._threads(request)) >= OLD:
            self.seen.append(path)
            connection: dict[str, Any] = {
                "nodes": [],
                "totalCount": 0,
                "pageInfo": {"endCursor": None, "hasNextPage": False},
            }
            pull: dict[str, Any] = {"headRefOid": f"{number:040x}", "reviewThreads": connection}
            return httpx.Response(200, json={"data": {"repository": {"pullRequest": pull}}})
        parts = path.strip("/").split("/")
        if len(parts) > 1 and parts[0] in ("pulls", "issues") and parts[1].isdigit():
            if (number := int(parts[1])) >= OLD:
                self.seen.append(path)
                return httpx.Response(200, json=self._pull(number) if len(parts) == 2 else [])
        elif len(parts) == 3 and parts[0] == "commits" and parts[1].startswith("0" * 30):
            self.seen.append(path)
            empty: Any = {"check_runs": [], "total_count": 0} if parts[2] == "check-runs" else []
            return httpx.Response(200, json=empty)
        response = super().handle(request)
        if path != "/pulls":
            return response
        rows = [*response.json(), *(self._pull(OLD + n) for n in reversed(range(self.old)))]
        page = int(request.url.params.get("page", "1"))
        last = -(-len(rows) // PAGE_SIZE)
        links = [f'<{API}/repositories/1/pulls?page={last}>; rel="last"']
        if page < last:
            links.append(f'<{API}/repositories/1/pulls?page={page + 1}>; rel="next"')
        return httpx.Response(
            200,
            json=rows[(page - 1) * PAGE_SIZE : page * PAGE_SIZE],
            headers={"Link": ", ".join(links)} if page < last else {},
        )

    def closed_read(self) -> set[int]:
        """The closed and merged pull requests whose details were read."""
        numbers = {int(path.split("/")[2]) for path in self.seen if path.startswith("/pulls/")}
        return numbers if self.merged else numbers - {4}


async def _open(store: Store, clock: FixedClock, repository: str = REPO) -> Ledger:
    if isinstance(store, SqliteStore):
        await store.migrate()
    ledger = Ledger(
        store,
        build_catalog(github_repository=repository),
        clock,
        github_repository=repository,
        merge_gate_policy=GatePolicy(),
        live_merge_controller=True,
    )
    ledger.start()
    return ledger


@pytest.mark.parametrize(("poll_seconds", "old"), [(60, 130), (600, 20)])
async def test_a_merge_behind_a_long_history_is_judged_before_its_deadline(
    tmp_path: Path, poll_seconds: int, old: int
) -> None:
    """No webhook, a new ledger, and more old pull requests than an hour of polls can read: the
    merge went past a failed check, and the audit says so rather than ``unreadable``."""
    provider = _History(old)
    clock = FixedClock(datetime.fromisoformat(LATER) + timedelta(minutes=5))
    credential = LocalGitHubCredential("TOKEN", {"TOKEN": "fixture"}, None)
    store = SqliteStore("demo", tmp_path)
    ledger = await _open(store, clock)
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(provider.handle)) as client:
            pulls = GitHubPoller(
                ledger, clock, REPO, credential, PullRequestFetcher(API, REPO), poll_seconds
            )
            details = GitHubDetailPoller(ledger, clock, GitHubReadClient(API, REPO), credential)

            async def poll() -> set[int]:
                """One poll; the closed and merged pull requests it read."""
                provider.seen.clear()
                assert await pulls.poll(client)
                await details.poll(client)
                read = provider.closed_read()
                assert len(read) == TERMINAL_PULL_DETAIL_BUDGET  # no more, and none left unused
                clock.advance(poll_seconds)
                return read

            assert 4 not in await poll()  # the history, with PR #4 open
            provider.merged = True
            assert 4 not in await poll()
            waiting = await ledger.fetch_cursor(REPO, PENDING_REVIEWS)
            assert pending_numbers(waiting) == {4}  # its commit is known, so its review waits

            polls, read = 0, set[int]()
            while not await reviews(ledger):
                read = await poll()
                await ledger.refresh_merge_controller()
                polls += 1
                assert polls * poll_seconds <= 2 * 3600, "never judged"
            assert (await reviews(ledger), polls) == (["checks_failed"], 1)
            [item] = await outside_items(ledger)
            assert item.context["detail"] == "failed at the merge: lint"
            assert 4 in read  # it spent one of the poll's two reads
            assert 4 not in await poll()  # and the history has both back
    finally:
        await ledger.stop()
        await store.close()


class _Rotation:
    """The detail reads of a repository's closed pull requests, chosen by a store."""

    def __init__(self, store: Store, ledger: Ledger, clock: FixedClock) -> None:
        self.store = store
        self.ledger = ledger
        self.clock = clock
        self.waiting: dict[int, str] = {}

    async def merged(self, *numbers: int) -> None:
        now = format_time(self.clock.now())

        async def save(uow: UnitOfWork) -> None:
            for number in numbers:
                head = f"{number:040x}"
                pull = PullRequest(REPO, number, "b", head, REPO, "merged", now, now, True, 1)
                await uow.save_pull_request(pull, historical=True)

        await self.ledger.run("system", save)

    async def mark(self, number: int, watermark: str) -> None:
        resource = f"{PULL_DETAIL_ATTEMPT_PREFIX}{number}"
        prior = await self.ledger.fetch_cursor(REPO, resource)
        generation = 1 if prior is None else prior.generation + 1
        cursor = FetchCursor(watermark, format_time(self.clock.now()), generation)
        await self.ledger.run("system", lambda uow: uow.save_fetch_cursor(REPO, resource, cursor))

    async def _save_waiting(self) -> None:
        held = {
            f"{REPO}#{number}@{number:040x}": {"number": number, "since": since}
            for number, since in self.waiting.items()
        }
        value = json.dumps(held) if held else ""
        cursor = FetchCursor(value, format_time(self.clock.now()), 1)
        await self.ledger.run(
            "system", lambda uow: uow.save_fetch_cursor(REPO, PENDING_REVIEWS, cursor)
        )

    async def queue(self, *numbers: int) -> None:
        self.waiting |= dict.fromkeys(numbers, format_time(self.clock.now()))
        await self._save_waiting()

    async def selected(self) -> list[int]:
        return [pull.number for pull in await self.store.github_pull_targets(REPO)]

    async def held(self) -> list[int]:
        return [pull.number for pull in await self.store.github_held_pull_targets(REPO)]

    async def poll(self, unreadable: frozenset[int] = frozenset()) -> list[int]:
        """Read what the store selects. A waiting merge is judged by its read, unless it is
        ``unreadable``; every other pull request is marked done."""
        self.clock.advance(60)
        pulls = await self.store.github_pull_targets(REPO)
        assert len(pulls) <= TERMINAL_PULL_DETAIL_BUDGET
        for pull in pulls:
            if pull.number in self.waiting and pull.number in unreadable:
                await self.mark(pull.number, REVIEW_WAIT)
                continue
            self.waiting.pop(pull.number, None)
            await self.mark(pull.number, f"{pull.updated_at}:{pull.version}")
        await self._save_waiting()
        return [pull.number for pull in pulls]


@pytest.fixture(params=["sqlite", "memory"])
async def rotation(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncGenerator[_Rotation]:
    store: Store = SqliteStore("demo", tmp_path) if request.param == "sqlite" else MemoryStore()
    clock = FixedClock()
    ledger = await _open(store, clock)
    try:
        await ledger.set_github_error(None)
        yield _Rotation(store, ledger, clock)
    finally:
        await ledger.stop()
        await store.close()


async def test_waiting_merges_come_first_whatever_was_read_of_them(rotation: _Rotation) -> None:
    await rotation.merged(*range(1, 21), 50, 51, 52)
    assert await rotation.selected() == [1, 2]
    await rotation.mark(51, "2026-01-01:1")  # read while it was open
    await rotation.mark(52, f"{JUNIT_WAIT}3")  # held for a JUnit read when its review was queued
    rotation.clock.advance(1)
    await rotation.queue(50)  # never read
    assert await rotation.selected() == [50, 1]
    assert await rotation.held() == [52]
    await rotation.queue(50, 51, 52)
    assert await rotation.held() == []  # a held read would spend its turn and judge nothing
    assert await rotation.poll() == [50, 51]
    assert await rotation.poll() == [52, 1]
    assert await rotation.poll() == [2, 3]


async def test_waiting_merges_take_turns_around_one_that_stays_unreadable(
    rotation: _Rotation,
) -> None:
    await rotation.merged(*range(1, 21), *range(50, 56))
    await rotation.queue(*range(50, 56))
    broken = frozenset({50})
    # First reads come before a second look at #50, and no old pull request comes before either.
    assert [await rotation.poll(broken) for _ in range(4)] == [
        [50, 51],
        [52, 53],
        [54, 55],
        [50, 1],
    ]


async def test_merges_that_stay_unreadable_leave_a_slot_to_the_history(
    rotation: _Rotation,
) -> None:
    """Even with a new one in every poll, none of which is ever judged."""
    await rotation.merged(*range(1, 11))
    arrivals = range(50, 60)
    polls: list[list[int]] = []
    for number in arrivals:
        await rotation.merged(number)
        await rotation.queue(number)
        polls.append(await rotation.poll(frozenset(arrivals)))
    assert polls == [[number, number - 49] for number in arrivals]
    # With no new merge they take turns in one slot, and in both once the history is read.
    await rotation.merged(11, 12)
    assert [await rotation.poll(frozenset(arrivals)) for _ in range(4)] == [
        [50, 11],
        [51, 12],
        [52, 53],
        [54, 55],
    ]


async def test_a_merge_nothing_judges_any_longer_loses_its_place(rotation: _Rotation) -> None:
    """Settings that end the reviews leave the queue as it was; its merges then come last."""
    await rotation.merged(*range(1, 7), 50)
    await rotation.queue(50)
    never = frozenset({50})
    assert await rotation.poll(never) == [50, 1]
    rotation.clock.advance(int(REVIEW_DEADLINE.total_seconds()))
    assert await rotation.poll(never) == [50, 2]  # one read past the deadline
    assert await rotation.poll(never) == [3, 4]
    assert await rotation.poll(never) == [5, 6]
    assert await rotation.poll(never) == [50]
