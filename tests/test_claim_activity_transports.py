"""Claim evidence through signed wakes, interval polling and both authenticated MCP transports."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from itertools import count
from pathlib import Path
from typing import Any

import httpx
import pytest

from conftest import write_config
from fakes import FixedClock
from patience import start_daemon, stop_daemon
from plotroom.adapters.github import GitHubPoller, LocalGitHubCredential
from plotroom.adapters.github import details as github_details
from plotroom.adapters.github.budget import RateBudget
from plotroom.adapters.github.details import GitHubDetailPoller
from plotroom.adapters.github.read import GitHubReadClient
from plotroom.adapters.github.wake import CLAIM_BRANCH, WakeTarget
from plotroom.app.config import load_config
from plotroom.app.serve import Daemon
from plotroom.app.tokens import TokenRegistry
from test_claim_activity import REPO, SHA
from test_claim_activity_ledger import opened, seed, tick
from test_github_webhooks import SECRET, Clock, Delivery, payload, receiver_for, sign
from test_transport_contract import Endpoint, Request, connection, message


async def test_signed_push_is_only_a_hint_and_missed_push_is_polled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FixedClock()
    timer = Clock()
    receiver, queues = await receiver_for({"demo": SECRET}, {"demo": REPO}, clock=timer)
    queue = queues["demo"]
    queue.claim_branches = {"alice"}
    queue.default_branch = "trunk"
    unrelated = payload(REPO, ref="refs/heads/unmapped", after="d" * 40)
    await Delivery(unrelated, event="push", signature=sign(unrelated)).to(receiver)
    assert queue.pending == 0
    body = payload(REPO, ref="refs/heads/alice", after="e" * 40)
    for _ in range(2):
        delivery = await Delivery(body, event="push", signature=sign(body)).to(receiver)
        assert delivery.status == 202
    timer.t += 2
    assert queue.take() == {WakeTarget(CLAIM_BRANCH, "alice")}
    assert not queue.take()
    budget = RateBudget(clock)
    api = GitHubReadClient("https://api.github.com", REPO, budget)
    head = SHA

    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/branches/alice"):
            return httpx.Response(200, json={"name": "alice", "commit": {"sha": head}})
        assert request.url.path.endswith("/pulls")
        assert request.url.params["head"] == "org:alice"
        return httpx.Response(200, json=[])

    async def skip_other_resources(*args: Any, **kwargs: Any) -> None:
        pass

    async with (
        opened(tmp_path, clock) as ledger,
        httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client,
    ):
        await seed(ledger, clock)
        poller = GitHubDetailPoller(
            ledger, clock, api, LocalGitHubCredential("TOKEN", {"TOKEN": "fixture"}, None)
        )
        monkeypatch.setattr(poller, "_poll_resources", skip_other_resources)
        clock.advance(60)
        await poller.forced_poll(
            client, [WakeTarget(CLAIM_BRANCH, "alice"), WakeTarget(CLAIM_BRANCH, "other")]
        )
        assert budget.requests == 2
        assert set(await tick(ledger, clock)) == {"#1", "#2"}
        clock.advance(1)
        head = "c" * 40
        await poller.poll(client)
        assert budget.requests == 4
        assert await tick(ledger, clock) == {}
        clock.advance(60)
        await poller.poll(client)
        assert set(await tick(ledger, clock)) == {"#1", "#2"}


@pytest.mark.parametrize("transport", ["http", "stdio"])
@pytest.mark.usefixtures("token_home")
async def test_claim_workflow_on_both_transports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: str
) -> None:
    config = write_config(tmp_path)
    config.write_text(
        config.read_text()
        + """
[projects.demo.workers.alice]
[projects.demo.github]
repository = "org/demo"
claim_quiet_seconds = 60
token_file = "fixture"
"""
    )
    (tmp_path / "fixture").write_text("test")
    options = load_config(config, {})
    registry = TokenRegistry(options.data_dir)
    orch = registry.issue("demo", "orchestrator", local=True)
    worker = registry.issue("demo", "worker:alice", local=True)
    clock = FixedClock()
    daemon = Daemon(options, clock=clock)

    async def pause(
        self: GitHubPoller, after: Callable[[httpx.AsyncClient], Awaitable[None]] | None = None
    ) -> None:
        await asyncio.Future[None]()

    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/branches/alice"):
            return httpx.Response(200, json={"name": "alice", "commit": {"sha": SHA}})
        assert request.url.path.endswith("/pulls")
        return httpx.Response(200, json=[])

    def client(credential: LocalGitHubCredential) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(reply))

    monkeypatch.setattr(GitHubPoller, "run", pause)
    monkeypatch.setattr(github_details, "repository_client", client)
    serving, port = await start_daemon(daemon)
    try:
        endpoint = Endpoint(
            f"http://127.0.0.1:{port}/mcp", config, orch, orch, worker, asyncio.Queue()
        )
        ids = count(2)

        async def call(send: Request, name: str, **args: Any) -> dict[str, Any]:
            number = next(ids)
            if name not in ("ingest", "next"):
                args["request_id"] = str(number)
            response = await send(
                message("modern", number, "tools/call", name=name, arguments=args)
            )
            result = json.loads(response["result"]["content"][0]["text"])
            assert result["ok"], result
            return result["data"]

        async with connection(endpoint, transport, "modern") as send:
            await call(
                send, "lane_start", lane="one", worker="alice", branch="alice", work_items=["#1"]
            )
        ledger = daemon.ledgers["demo"]
        assert ledger.read_claim_branches
        async with connection(replace(endpoint, token=worker), transport, "modern") as send:
            await call(
                send, "claim", lane="one", globs=["a"], reason="editing", item="#1", branch="alice"
            )
            assert ledger.claim_branches == {"alice"}
            await call(send, "lane_update", lane="one", waiting_on=None, item="#1", unpushed=True)
            invalid = await send(
                message(
                    "modern",
                    next(ids),
                    "tools/call",
                    name="lane_update",
                    arguments={
                        "lane": "one",
                        "waiting_on": None,
                        "item": "#1",
                        "unpushed": "no",
                        "request_id": "coerced",
                    },
                )
            )
            assert "error" in invalid or invalid["result"].get("isError"), invalid
            state = await ledger.run("system", lambda uow: uow.activity.claim_evidence())
            assert state.items["one"]["#1"].unpushed
            await call(send, "lane_update", lane="one", waiting_on=None, item="#1", unpushed=False)
            await call(
                send,
                "ingest",
                kind="claude.session_message",
                session_id="test",
                body="update",
                upstream_id="status",
                item="#1",
            )
            await ledger.observe_claims(await ledger.read_claim_branches(["alice"]))
            clock.advance(60)
            await ledger.observe_claims(await ledger.read_claim_branches(["alice"]))
            await tick(ledger, clock)
            [proposal] = (await call(send, "next", kind="claim_release_proposal"))["items"]
            audit = await call(send, "release", lane="one", globs=["a"], proposal=proposal["id"])
            assert not ledger.claim_branches
            assert audit["work_items"] == ["#1"]
            assert audit["worker_evidence"]["#1"]["message_at"]
    finally:
        await stop_daemon(daemon, serving)


async def test_interrupted_read_after_tip_change_withdraws_proposal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from plotroom.core.events import LedgerError
    from test_claim_activity_ledger import CONFIRM, ORCH

    clock = FixedClock()

    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/branches/alice"):
            return httpx.Response(200, json={"name": "alice", "commit": {"sha": "b" * 40}})
        return httpx.Response(429)

    def client(credential: LocalGitHubCredential) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(reply))

    monkeypatch.setattr(github_details, "repository_client", client)
    async with opened(tmp_path, clock) as ledger:
        await seed(ledger, clock)
        clock.advance(60)
        from test_claim_activity_ledger import observe

        await observe(ledger, clock)
        first = (await tick(ledger, clock))["#1"]
        clock.advance(1)
        api = GitHubReadClient("https://api.github.com", REPO, RateBudget(clock))
        poller = GitHubDetailPoller(
            ledger, clock, api, LocalGitHubCredential("TOKEN", {"TOKEN": "fixture"}, None)
        )
        ledger.read_claim_branches = poller.confirm_claim_branches
        with pytest.raises(LedgerError, match="proposal"):
            await ledger.execute(ORCH, "release", "limited", {**CONFIRM, "proposal": first})
        clock.advance(1)
        await observe(ledger, clock)
        assert not await tick(ledger, clock)
