"""A failed train's hold must still reach its original lane at the last delivery check."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from fakes import FixedClock
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.adapters.store_sqlite.pickup_sql import SqlitePickups
from plotroom.adapters.store_sqlite.trains_sql import SqliteTrains
from plotroom.adapters.switchboard import Switchboard
from plotroom.app.runtime import ProjectRuntime
from plotroom.core.actions import SWITCHBOARD_SEND, Action
from plotroom.core.catalog import build_catalog, register_bridge
from plotroom.core.lanes import Lane
from plotroom.core.ledger import Ledger
from plotroom.core.trains import TRAIN_REVIEW, TrainQueue, TrainResult
from plotroom.core.trigger_actions import DeliveryRoute
from plotroom.core.unit_of_work import UnitOfWork
from test_conflicts import items
from test_github_details import REPO
from test_merge_gate_main import CHECKED_AT
from test_trains import FIRST, LIMITS, pins, sha, stack

OWNER = Lane("original", "worker1", (), "work/2")
OTHER = Lane("other", "worker1", (), "work/3")
RELAY = DeliveryRoute("switchboard", "fixture-peer")
DESKTOP = DeliveryRoute("claude", "fixture-session")
BOARD = "fixture-board"
FAIL = TrainResult("failure", False, 2)
KEY = f"send:train_hold:{REPO}:{FIRST.candidate_sha}:2"


@asynccontextmanager
async def project(
    root: Path,
    clock: FixedClock,
    trace: list[Action],
    *,
    route: DeliveryRoute | None = RELAY,
    board: str | None = BOARD,
    shared: bool = False,
    reused: bool = False,
    seed: bool = False,
    drain_enabled: bool = True,
    tracking: bool = True,
) -> AsyncGenerator[tuple[Ledger, ProjectRuntime]]:
    store = SqliteStore("test", root)
    await store.migrate()
    routes = {OWNER.worker: route} if route else {}
    if route and reused:
        routes["worker2"] = route
    catalog = build_catalog(
        frozenset({"worker1", "worker2"}),
        github_repository=REPO,
        shared_workers=frozenset({OWNER.worker}) if shared else frozenset(),
        delivery_routes=routes,
    )
    if board:
        register_bridge(catalog, board, {}, routes)
    ledger = Ledger(
        store,
        catalog,
        clock,
        github_repository=REPO,
        train_limits=LIMITS if tracking else None,
        drain_enabled=drain_enabled,
        relay_board=board,
    )

    async def record(action: Action) -> None:
        trace.append(action)

    async def prepare(uow: UnitOfWork) -> None:
        await stack(TrainQueue(uow, uow.trains, REPO, LIMITS, routes))
        await uow.save_lane(OWNER)
        await uow.save_lane(OTHER)

    ledger.start()
    try:
        if seed:
            await ledger.run("system", prepare)
            await ledger.train_result("clerk", FIRST, FAIL)
        yield (
            ledger,
            ProjectRuntime(
                ledger,
                clock,
                tick_seconds=60,
                action_attempts=3,
                delivery_routes=routes,
                handlers={SWITCHBOARD_SEND: record},
            ),
        )
    finally:
        await ledger.stop()
        await store.close()


async def archive(ledger: Ledger, lane: Lane = OTHER) -> None:
    await ledger.run("system", lambda u: u.save_lane(replace(lane, state="archived")))


async def reviewed(ledger: Ledger) -> str:
    [item] = await items(ledger, TRAIN_REVIEW.name)
    assert item.role == "orchestrator"
    assert item.context["lane"] == OWNER.id
    assert item.context["pr"] == 2
    assert item.context["candidate_sha"] == FIRST.candidate_sha
    assert "fixture-" not in str(item.context)
    assert await ledger.pending_action() is None
    return item.id


@pytest.mark.parametrize(
    "change",
    [
        "unique",
        "both",
        "shared",
        "archived",
        "missing",
        "address",
        "channel",
        "board",
        "no-board",
        "reused",
        "head",
        "branch",
        "legacy",
    ],
)
async def test_resume_failed_train(tmp_path: Path, change: str) -> None:
    trace: list[Action] = []
    review_id = None
    clock = FixedClock(CHECKED_AT)
    async with project(tmp_path, clock, trace, seed=True) as (ledger, _):
        assert not await items(ledger, TRAIN_REVIEW.name)
        if change != "both":
            await archive(ledger, OWNER if change == "archived" else OTHER)
        if change in ("head", "branch"):

            async def move(uow: UnitOfWork) -> None:
                pull = await uow.pull_request(REPO, 2)
                assert pull
                moved = (
                    replace(pull, head_sha=sha(99))
                    if change == "head"
                    else replace(pull, branch="work/99")
                )
                await uow.save_pull_request(moved)

            await ledger.run("system", move)
        if change == "legacy":
            action = await ledger.pending_action()
            assert action
            old = {k: action.payload[k] for k in ("worker", "text")}
            await ledger.run("system", lambda u: u.update_action(replace(action, payload=old)))

    async with project(
        tmp_path,
        clock,
        trace,
        route={
            "missing": None,
            "address": replace(RELAY, destination="changed"),
            "channel": DESKTOP,
        }.get(change, RELAY),
        board={"board": "other-board", "no-board": None}.get(change, BOARD),
        shared=change == "shared",
        reused=change == "reused",
    ) as (ledger, runtime):
        assert await runtime.run_one_action()
        if change == "unique":
            [sent] = trace
            assert sent.key == KEY
            assert sent.payload["to"] == RELAY.destination
            assert sent.payload["lane"] == OWNER.id
            assert "#2" in sent.payload["body"]
            assert FIRST.candidate_sha in sent.payload["body"]
            assert not await items(ledger, TRAIN_REVIEW.name)
        else:
            assert not trace
            review_id = await reviewed(ledger)

    async with project(tmp_path, clock, trace) as (ledger, runtime):
        await ledger.train_result("clerk", FIRST, FAIL)
        assert not await runtime.run_one_action()
        assert len(trace) == int(change == "unique")
        if change != "unique":
            assert await reviewed(ledger) == review_id
        if change in ("unique", "address"):
            later = pins(200, 2)
            await ledger.train_submit("clerk", later)
            await ledger.train_result("clerk", later, replace(FAIL, result_id="second"))
            assert await runtime.run_one_action()
            assert len(trace) == 1 + int(change == "unique")
            assert trace[-1].key == KEY.replace(FIRST.candidate_sha, later.candidate_sha)


@pytest.mark.parametrize("change", ["lane", "bridge", "unchanged", "board", "timeout"])
async def test_registration_wait_rechecks_ownership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    clock = FixedClock(CHECKED_AT)
    async with project(tmp_path, clock, [], seed=True) as (ledger, runtime):
        await archive(ledger)
        board = "second" if change == "board" else BOARD
        relay = Switchboard(ledger, board, ("unused",), {RELAY.destination: OWNER.worker})
        registered = asyncio.Event()

        async def register() -> bool:
            registered.set()
            if change in ("lane", "timeout"):
                await ledger.run("system", lambda u: u.save_lane(replace(OTHER, id="new")))
                if change == "timeout":
                    raise TimeoutError
            elif change == "bridge":
                assert await lease(ledger, RELAY, "handoff")
            monkeypatch.setattr(relay, "_session", Mock())
            return True

        send = AsyncMock(return_value={"id": 1, "to": RELAY.destination})
        monkeypatch.setattr("plotroom.adapters.switchboard.call_relay", send)
        monkeypatch.setattr(relay, "_ready", Mock(wait=register))
        runtime.handlers = {SWITCHBOARD_SEND: relay.send}
        runtime.action_attempts = 1
        assert await runtime.run_one_action()
        assert registered.is_set()
        if change == "unchanged":
            send.assert_awaited_once()
            assert send.await_args
            assert send.await_args.args[2]["idempotency_key"] == KEY
            assert await ledger.pending_action() is None
        else:
            send.assert_not_awaited()
            if change == "bridge":
                assert await lease(ledger, RELAY, "handoff")
            else:
                review_id = await reviewed(ledger)
                assert not await runtime.run_one_action()
                assert await reviewed(ledger) == review_id
                assert not await items(ledger, "failed_action")


async def lease(ledger: Ledger, route: DeliveryRoute, request: str) -> dict[str, Any] | None:
    if route == RELAY:
        result = await ledger.execute("bridge", "bridge_lease", request, {"board": BOARD})
    else:
        result = await ledger.execute("drain", "outbox_lease", request, {})
    return result.result["lease"]


@pytest.mark.parametrize("route", [RELAY, DESKTOP])
@pytest.mark.parametrize("change", ["before", "after", "expired", "done"])
async def test_lease_and_replay(tmp_path: Path, route: DeliveryRoute, change: str) -> None:
    trace: list[Action] = []
    clock = FixedClock(CHECKED_AT)
    async with project(tmp_path, clock, trace, route=route, seed=True) as (ledger, runtime):
        await archive(ledger)
        if route == DESKTOP:
            assert await runtime.run_one_action()
        if change == "before":
            await archive(ledger, OWNER)
            assert await lease(ledger, route, "lease") is None
        else:
            grant = await lease(ledger, route, "lease")
            assert grant
            assert grant["action_key"] == KEY
            assert grant.get("to", grant.get("session_id")) == route.destination
            clock.advance(10)
            replay = await lease(ledger, route, "lease")
            assert replay
            assert replay["act_id"] == grant["act_id"]
            if route == RELAY:
                assert replay["lease_seconds"] == 50
                assert not await runtime.run_one_action()
            if change == "done":
                role, command = (
                    ("bridge", "bridge_done") if route == RELAY else ("drain", "outbox_done")
                )
                await ledger.execute(role, command, "done", {"act_id": grant["act_id"]})
            elif change == "expired":
                clock.advance(50)
            else:
                await archive(ledger, OWNER)

    async with project(tmp_path, clock, trace, route=route) as (ledger, runtime):
        assert await lease(ledger, route, "lease") is None
        if change == "expired":
            if route == RELAY:
                assert await runtime.run_one_action()
                assert [a.key for a in trace] == [KEY]
            else:
                assert await lease(ledger, route, "fresh")
        else:
            assert not trace
            clock.advance(61)
            assert await lease(ledger, route, "fresh") is None
        if change in ("before", "after"):
            await reviewed(ledger)
        else:
            assert not await items(ledger, TRAIN_REVIEW.name)


async def test_bridge_receipt_cannot_grant_for_different_requested_board(tmp_path: Path) -> None:
    clock = FixedClock(CHECKED_AT)
    async with project(tmp_path, clock, [], seed=True) as (ledger, _):
        await archive(ledger)
        assert await lease(ledger, RELAY, "request")
        wrong = await ledger.execute("bridge", "bridge_lease", "request", {"board": "other"})
        assert wrong.result["lease"] is None
        assert await lease(ledger, RELAY, "request")


async def test_lease_expiring_during_referral_stays_retired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FixedClock(CHECKED_AT)
    async with project(tmp_path, clock, [], route=DESKTOP, seed=True) as (ledger, runtime):
        await archive(ledger)
        assert await runtime.run_one_action()
        assert await lease(ledger, DESKTOP, "first")
        await ledger.run("system", lambda u: u.save_lane(replace(OTHER, id="new")))
        clock.advance(59)
        live = SqlitePickups.live_lease

        async def expiring(store: SqlitePickups, key: str, act_id: str, now: datetime) -> bool:
            valid = await live(store, key, act_id, now)
            clock.advance(1)
            return valid

        monkeypatch.setattr(SqlitePickups, "live_lease", expiring)
        assert await lease(ledger, DESKTOP, "first") is None
        await reviewed(ledger)
        await archive(ledger, replace(OTHER, id="new"))
        assert await lease(ledger, DESKTOP, "fresh") is None


@pytest.mark.parametrize("tracking", [False, True])
@pytest.mark.parametrize("leased", [False, True])
async def test_staged_hold_reconciles_without_a_drain(
    tmp_path: Path, leased: bool, tracking: bool
) -> None:
    clock = FixedClock(CHECKED_AT)
    trace: list[Action] = []
    async with project(tmp_path, clock, trace, route=DESKTOP, seed=True) as (ledger, runtime):
        await archive(ledger)
        assert await runtime.run_one_action()
        if leased:
            assert await lease(ledger, DESKTOP, "first")

    async with project(tmp_path, clock, trace, drain_enabled=False, tracking=tracking) as (
        ledger,
        runtime,
    ):
        await ledger.initialize_overlaps()
        if leased:
            assert not await items(ledger, TRAIN_REVIEW.name)
            clock.advance(60)
            assert await runtime.tick_if_due()
        review_id = await reviewed(ledger)
        assert not await runtime.run_one_action()
        assert not trace

    async with project(tmp_path, clock, trace, route=DESKTOP) as (ledger, _):
        await ledger.initialize_overlaps()
        assert await lease(ledger, DESKTOP, "fresh") is None
        assert await reviewed(ledger) == review_id


async def test_slow_hold_validation_cannot_grant_an_expired_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FixedClock(CHECKED_AT)
    async with project(tmp_path, clock, [], route=DESKTOP, seed=True) as (ledger, runtime):
        await archive(ledger)
        assert await runtime.run_one_action()
        read = SqliteTrains.hold_action

        async def slow(store: SqliteTrains, key: str) -> Action | None:
            clock.advance(60)
            return await read(store, key)

        with monkeypatch.context() as patch:
            patch.setattr(SqliteTrains, "hold_action", slow)
            assert await lease(ledger, DESKTOP, "slow") is None
        assert await lease(ledger, DESKTOP, "fresh")
        assert not await lease(ledger, DESKTOP, "busy")


async def test_two_ready_lanes_cannot_select_a_hold_by_sort_order(tmp_path: Path) -> None:
    trace: list[Action] = []
    async with project(tmp_path, FixedClock(CHECKED_AT), trace, seed=True) as (ledger, runtime):
        await archive(ledger)
        await ledger.execute(
            "orchestrator",
            "lane_start",
            "start",
            {"lane": "second", "worker": "worker2", "branch": OWNER.branch, "work_items": []},
        )
        for worker, lane in (("worker1", OWNER.id), ("worker2", "second")):
            await ledger.execute(
                f"worker:{worker}", "lane_ready", lane, {"lane": lane, "pr": 2, "head_sha": sha(2)}
            )
        assert await runtime.run_one_action()
        assert not trace
        await reviewed(ledger)
