"""Scheduled and forced reads use the same bounded API path, even without a PR."""

from datetime import timedelta
from typing import Any

import httpx
import pytest

from fakes import START, FixedClock
from plotroom.adapters.github import GitHubRateLimited, GitHubUnavailable
from plotroom.adapters.github.branch_activity import fetch_branch_activity
from plotroom.adapters.github.budget import RateBudget, RateFloor
from plotroom.adapters.github.enterprise import GitHubEnterprise
from plotroom.adapters.github.read import GitHubReadClient
from plotroom.adapters.github.wake import ForcedAllowance, ForcedReadStopped, WakeQueue
from plotroom.core.claim_activity import BranchObservation

REPO = "org/demo"
BRANCH = "feature/one#2"
SHA = "a" * 40
TIP = {"name": BRANCH, "commit": {"sha": SHA}}
PULL: dict[str, Any] = {
    "number": 8,
    "state": "open",
    "base": {"repo": {"full_name": REPO}},
    "head": {"repo": {"full_name": REPO}, "ref": BRANCH, "sha": SHA},
}


@pytest.mark.parametrize("pulls", [(), (8,)])
async def test_read_scoped_to_trusted_origin_and_charged_without_hints(
    pulls: tuple[int, ...],
) -> None:
    clock = FixedClock()
    budget = RateBudget(clock)
    host = GitHubEnterprise("https://git.example.org")
    api = GitHubReadClient(host.rest, REPO, budget, enterprise=host)

    def reply(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test"
        assert request.method == "GET"
        clock.advance(1)
        if budget.requests == 1:
            assert str(request.url) == f"{host.rest}/repos/{REPO}/branches/feature%2Fone%232"
            return httpx.Response(200, json=TIP)
        assert str(request.url).split("?")[0] == f"{host.rest}/repos/{REPO}/pulls"
        assert request.url.params["head"] == f"org:{BRANCH}"
        assert request.url.params["state"] == "open"
        return httpx.Response(200, json=[PULL] if pulls else [])

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        result = await fetch_branch_activity(api, client, "test", BRANCH, clock)
    assert result == BranchObservation(REPO, BRANCH, START, SHA, pulls)
    assert budget.requests == 2


INVALID_READS: list[tuple[dict[str, Any], list[dict[str, Any]]]] = [
    ({}, []),
    ({"name": "other", "commit": TIP["commit"]}, []),
    ({"name": BRANCH, "commit": {"sha": "bad"}}, []),
    (TIP, [{}]),
    (TIP, [{**PULL, "state": "closed"}]),
    (TIP, [{**PULL, "head": {**PULL["head"], "ref": "sibling"}}]),
    (TIP, [{**PULL, "head": {**PULL["head"], "sha": "b" * 40}}]),
    (TIP, [{**PULL, "head": {**PULL["head"], "repo": {"full_name": "fork/demo"}}}]),
    (TIP, [{**PULL, "base": {"repo": {"full_name": "other/demo"}}}]),
    (TIP, [PULL, PULL]),
]


@pytest.mark.parametrize(("tip", "pulls"), INVALID_READS)
async def test_wrong_or_incomplete_evidence_cannot_be_quiet(
    tip: dict[str, Any], pulls: list[dict[str, Any]]
) -> None:
    clock = FixedClock()
    api = GitHubReadClient("https://api.github.com", REPO, RateBudget(clock))

    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=pulls if request.url.path.endswith("/pulls") else tip)

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        with pytest.raises(GitHubUnavailable):
            await fetch_branch_activity(api, client, "test", BRANCH, clock)


@pytest.mark.parametrize("stop", ["cooldown", "floor", "reserve", "limited", "partial", "missing"])
async def test_incomplete_read_never_returns_an_empty_pull_set(stop: str) -> None:
    clock = FixedClock()
    budget = RateBudget(clock, RateFloor(count=10))
    api = GitHubReadClient("https://api.github.com", REPO, budget)
    until = START + timedelta(seconds=60)
    if stop == "cooldown":
        budget.note_cooldown(until)
    if stop == "reserve":
        budget.remaining, budget.reset = 7, until

    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/pulls"):
            if stop == "partial":
                return httpx.Response(
                    200,
                    json=[],
                    headers={"Link": '<https://api.github.com/page?page=2>; rel="next"'},
                )
            if stop == "limited":
                return httpx.Response(429)
            return httpx.Response(200, json=[])
        if stop == "missing":
            return httpx.Response(404)
        return httpx.Response(
            200,
            json=TIP,
            headers={
                "X-RateLimit-Remaining": "10" if stop == "floor" else "42",
                "X-RateLimit-Reset": str(int(until.timestamp())),
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        with pytest.raises(GitHubRateLimited if stop == "limited" else GitHubUnavailable):
            await fetch_branch_activity(api, client, "test", BRANCH, clock)
    assert budget.requests == {"cooldown": 0, "reserve": 0, "floor": 1, "missing": 1}.get(stop, 2)


async def test_forced_read_yields_to_interval_poll_between_requests() -> None:
    clock = FixedClock()
    budget = RateBudget(clock)
    api = GitHubReadClient("https://api.github.com", REPO, budget)
    queue = WakeQueue(now=lambda: clock.now().timestamp())
    allowance = ForcedAllowance(queue, budget, deadline=START.timestamp() + 1)

    def reply(request: httpx.Request) -> httpx.Response:
        assert "/branches/" in request.url.path
        clock.advance(1)
        return httpx.Response(200, json=TIP)

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        with budget.admitting(allowance), pytest.raises(ForcedReadStopped):
            await fetch_branch_activity(api, client, "test", BRANCH, clock)
    assert budget.requests == 1
