"""Pickup transitions with real writer, board, ownership and delivery doubles.

Until the store is wired, the fixture carries the immutable pickup rows between ledger opens.
"""

import asyncio
import json
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from drain_standin import DrainStandIn
from fakes import FixedClock
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.adapters.switchboard import Switchboard
from plotroom.app.config import load_config
from plotroom.app.runtime import ProjectRuntime
from plotroom.core.actions import SWITCHBOARD_SEND
from plotroom.core.catalog import build_catalog
from plotroom.core.claim_release import ClaimPolicy
from plotroom.core.commands import Command
from plotroom.core.events import FieldSpec, LedgerError, format_time
from plotroom.core.lane_binding import SessionCheckout
from plotroom.core.ledger import Ledger
from plotroom.core.next_items import Item
from plotroom.core.pickup import (
    MISSED_PICKUP,
    Pickup,
    PickupPolicy,
    accept_pickup,
    check_pickup,
    enqueue_urgent,
    owns_worker_lane,
    prepare_urgent,
    reserve_delivery,
)
from plotroom.core.pickup_stops import (
    WORKER_STOPPED,
    LaneMonitor,
    check_heartbeat,
    report_worker,
)
from plotroom.core.roles import WriterRule
from plotroom.core.trigger_actions import DeliveryRoute
from plotroom.core.unit_of_work import UnitOfWork
from test_trigger_actions import REPO, ROUTES, drain, pull, runtime, trigger

POLICY = PickupPolicy(timedelta(seconds=10), 2, timedelta(seconds=5))
GAP = timedelta(seconds=30)
LANE = FieldSpec("lane", "str")


@asynccontextmanager
async def project(
    directory: Path,
    clock: FixedClock,
    rows: dict[str, Pickup],
    *,
    shared: frozenset[str] = frozenset(),
    claim_policy: ClaimPolicy | None = None,
) -> AsyncGenerator[Ledger]:
    store = SqliteStore("demo", directory)
    await store.migrate()
    catalog = build_catalog(
        frozenset(ROUTES), github_repository=REPO, delivery_routes=ROUTES, shared_workers=shared
    )
    catalog.register_item(MISSED_PICKUP)
    catalog.register_item(WORKER_STOPPED)
    catalog.commands.register(
        Command(
            "urgent_send",
            (LANE, FieldSpec("text", "str"), FieldSpec("item", "str", required=False)),
            partial(prepare_urgent, policy=POLICY),
            lane_scoped=True,
        ),
        rules=(WriterRule("orchestrator"),),
    )

    async def pickup(uow: UnitOfWork, args: dict[str, Any]) -> dict[str, Any]:
        row = await accept_pickup(uow, rows.get(args["message"]), args)
        rows[row.message] = row
        assert row.picked_up_at is not None
        return {"picked_up_at": format_time(row.picked_up_at)}

    catalog.commands.register(
        Command("pickup", (LANE, FieldSpec("message", "str")), pickup, lane_scoped=True),
        rules=(WriterRule("worker", partial(owns_worker_lane, shared_workers=shared)),),
    )
    ledger = Ledger(
        store,
        catalog,
        clock,
        github_repository=REPO,
        claim_policy=claim_policy,
        drain_enabled=True,
        watcher_roles=("worker:desktop",),
    )
    ledger.start()
    try:
        yield ledger
    finally:
        await ledger.stop()
        await store.close()


async def start(ledger: Ledger, worker: str = "desktop", lane: str = "a", item: str = "#1") -> None:
    await ledger.execute(
        "orchestrator",
        "lane_start",
        lane,
        {
            "lane": lane,
            "worker": worker,
            "branch": "branch-1" if lane == "a" else lane,
            "work_items": [item],
        },
    )


async def send(ledger: Ledger, rows: dict[str, Pickup], request: str = "send") -> Pickup:
    args = {"lane": "a", "item": "Sample/Project#1", "text": "check this"}
    result = await ledger.execute("orchestrator", "urgent_send", request, args)

    async def queue(uow: UnitOfWork) -> Pickup:
        cause = await uow.find_event("core", "core.urgent_send", f"orchestrator:{request}")
        assert cause is not None
        return await enqueue_urgent(uow, cause, routes=ROUTES, board="fixture-board")

    if not result.replayed:
        row = await ledger.run("system", queue)
        rows[row.message] = row
    return rows[result.result["message"]]


async def items(ledger: Ledger, kind: str = MISSED_PICKUP.name) -> list[Item]:
    return [item for item in (await ledger.read_board("orchestrator"))[1] if item.kind == kind]


async def tick(ledger: Ledger, rows: dict[str, Pickup]) -> None:
    for message, row in rows.items():
        rows[message] = await ledger.run("system", partial(check_pickup, pickup=row))


async def attempt(
    ledger: Ledger,
    rows: dict[str, Pickup],
    message: str,
    *,
    shared: frozenset[str] = frozenset(),
    lease_seconds: int = 0,
) -> Pickup | None:
    async def reserve(uow: UnitOfWork) -> Pickup | None:
        return await reserve_delivery(
            uow,
            rows[message],
            policy=POLICY,
            routes=ROUTES,
            board="fixture-board",
            shared_workers=shared,
            lease_until=uow.now() + timedelta(seconds=lease_seconds),
        )

    result = await ledger.run("system", reserve)
    if result is not None:
        rows[message] = result
    return result


@pytest.mark.parametrize("worker", ["desktop", "relay"])
@pytest.mark.parametrize("timely", [True, False])
async def test_channel_receipt_never_counts_as_pickup(
    tmp_path: Path, worker: str, timely: bool
) -> None:
    clock = FixedClock()
    rows: dict[str, Pickup] = {}
    async with project(tmp_path, clock, rows) as ledger:
        await start(ledger, worker)
        row = await send(ledger, rows)
        assert await send(ledger, rows) == row
        assert await attempt(ledger, rows, row.message)
        if worker == "desktop":
            assert await runtime(ledger, clock).run_one_action()
            lease = (await drain(ledger, "outbox_lease", "lease"))["lease"]
            receiver = DrainStandIn()
            receiver.deliver(lease)
            await drain(ledger, "outbox_done", "done", act_id=lease["act_id"])
            [(key, (_, text))] = receiver.deliveries.items()
        else:
            for name in ("available", "acked", "send-first"):
                (tmp_path / name).touch()
            relay = Switchboard(
                ledger,
                "fixture-board",
                (
                    sys.executable,
                    str(Path(__file__).with_name("switchboard_child.py")),
                    str(tmp_path),
                ),
                {"fixture-peer": worker},
            )
            task = asyncio.create_task(relay.run())
            try:
                async with asyncio.timeout(10):
                    assert await runtime(
                        ledger, clock, {SWITCHBOARD_SEND: relay.send}
                    ).run_one_action()
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            sent = json.loads((tmp_path / "send-retry").read_text())
            key, text = sent["idempotency_key"], json.loads(sent["body"])["body"]
        assert key == row.action_key
        assert row.message in text
        assert "check this" in text
        assert rows[row.message].picked_up_at is None
        clock.advance(9)
        args = {"lane": "a", "message": row.message}
        if timely:
            await ledger.execute(f"worker:{worker}", "pickup", "receipt", args)
        await tick(ledger, rows)
        assert not await items(ledger)
    clock.advance(1)
    async with project(tmp_path, clock, rows) as ledger:
        await tick(ledger, rows)
        if timely:
            assert (await ledger.execute(f"worker:{worker}", "pickup", "receipt", args)).replayed
            assert not await items(ledger)
            assert await attempt(ledger, rows, row.message) is None
        else:
            [miss] = await items(ledger)
            assert miss.subject_ref == row.message


@pytest.mark.parametrize("tick_first", [True, False])
async def test_late_pickup_before_delivery_updates_one_occurrence(
    tmp_path: Path, tick_first: bool
) -> None:
    clock = FixedClock()
    rows: dict[str, Pickup] = {}
    async with project(tmp_path, clock, rows) as ledger:
        await start(ledger)
        row = await send(ledger, rows)
        clock.advance(10)
        if tick_first:
            await tick(ledger, rows)
            [miss] = await items(ledger)
            assert miss.role == "orchestrator"
            assert miss.context["proposal"] == "reassign"
            await ledger.execute("orchestrator", "ack", "handled", {"item": miss.id})
            assert rows[row.message].picked_up_at is None
            assert await attempt(ledger, rows, row.message)
        args = {"message": row.message, "lane": row.lane}
        result = await ledger.execute("worker:desktop", "pickup", "first", args)
        assert result.result["picked_up_at"] == format_time(row.deadline)
        item_id = rows[row.message].miss_item
        assert item_id is not None
    async with project(tmp_path, clock, rows) as ledger:
        clock.advance(60)
        before = await ledger.head_seq()
        await tick(ledger, rows)
        assert (await ledger.execute("worker:desktop", "pickup", "first", args)).replayed
        assert await ledger.head_seq() == before
        assert (
            await ledger.execute("worker:desktop", "pickup", "again", args)
        ).result == result.result
        assert await attempt(ledger, rows, row.message) is None
        item = await ledger.run("system", lambda uow: uow.find_item(item_id))
        assert item is not None
        assert item.context["picked_up_at"] == result.result["picked_up_at"]
        assert item.state == ("closed" if tick_first else "open")
        assert await items(ledger) == ([] if tick_first else [item])


async def test_explicit_lane_and_message_and_recorded_scope_on_replay(tmp_path: Path) -> None:
    clock = FixedClock()
    rows: dict[str, Pickup] = {}
    shared = frozenset({"desktop"})
    async with project(tmp_path, clock, rows, shared=shared) as ledger:
        await start(ledger)
        row = await send(ledger, rows)
        args = {"lane": "a", "message": row.message}
        good = SessionCheckout("worktree", branch="branch-1")
        with pytest.raises(LedgerError, match="binding"):
            await ledger.execute("worker:desktop", "pickup", "missing", args)
        assert await attempt(ledger, rows, row.message, shared=shared) is None
        await start(ledger, lane="b", item="#2")
        sibling = SessionCheckout("worktree", branch="b")
        for role, checkout, target in (
            ("worker:relay", good, args),
            ("orchestrator", good, args),
            ("worker:desktop", None, args),
            ("worker:desktop", SessionCheckout("detached"), args),
            ("worker:desktop", sibling, args),
            ("worker:desktop", sibling, {**args, "lane": "b"}),
            ("worker:desktop", good, {**args, "message": "other"}),
            ("worker:desktop", good, {"message": row.message}),
            ("worker:desktop", good, {"lane": "a"}),
        ):
            with pytest.raises(LedgerError):
                await ledger.execute(role, "pickup", "receipt", target, checkout=checkout)
        assert rows[row.message] == row
        clock.advance(10)
        await tick(ledger, rows)
        assert await attempt(ledger, rows, row.message) is None
        [miss] = await items(ledger)
        assert miss.context["proposal"] == "reassign"
        await ledger.execute("worker:desktop", "pickup", "receipt", args, checkout=good)
        with pytest.raises(LedgerError, match="another target"):
            await ledger.execute(
                "worker:desktop", "pickup", "receipt", {**args, "lane": "b"}, checkout=sibling
            )


async def test_bounded_attempts_across_restart_and_lease_expiry(tmp_path: Path) -> None:
    clock = FixedClock()
    rows: dict[str, Pickup] = {}
    async with project(tmp_path, clock, rows) as ledger:
        await start(ledger)
        row = await send(ledger, rows)
        assert await attempt(ledger, rows, row.message)
        clock.advance(9)
        assert await attempt(ledger, rows, row.message) is None
        clock.advance(1)
        await tick(ledger, rows)
        assert await attempt(ledger, rows, row.message, lease_seconds=1) is None
        first = await attempt(ledger, rows, row.message)
        assert first
        assert first.attempts == 2
        assert first.action_key == row.action_key
    async with project(tmp_path, clock, rows) as ledger:
        assert await attempt(ledger, rows, row.message) is None
        clock.advance(5)
        last = await attempt(ledger, rows, row.message)
        assert last
        assert last.attempts == 3
        assert last.action_key == row.action_key
        clock.advance(60)
        await tick(ledger, rows)
        assert await attempt(ledger, rows, row.message) is None
        [miss] = await items(ledger)
        assert miss.context["proposal"] == "reassign"
        [lane] = (await ledger.read_board("orchestrator"))[3]
        assert lane.worker == row.worker
        assert lane.work_items == ("#1",)


async def test_finished_assignment_and_late_replay_leave_new_owners_claim_intact(
    tmp_path: Path,
) -> None:
    clock = FixedClock()
    rows: dict[str, Pickup] = {}
    async with project(tmp_path, clock, rows) as ledger:
        await start(ledger)
        row = await send(ledger, rows)
        assert await attempt(ledger, rows, row.message)
        await pull(ledger, 1, state="open")
        await ledger.execute(
            "worker:desktop",
            "lane_ready",
            "ready",
            {"lane": "a", "head_sha": "a" * 40, "pr": 1, "checklist": []},
        )
        await pull(ledger, 1)
        await start(ledger, "relay", "next", f"{REPO}#1")
        await ledger.execute(
            "worker:relay",
            "claim",
            "claim",
            {"lane": "next", "globs": ["src/**"], "reason": "new assignment"},
        )
        clock.advance(10)
        await tick(ledger, rows)
        assert await attempt(ledger, rows, row.message) is None
        args = {"lane": "a", "message": row.message}
        await ledger.execute("worker:desktop", "pickup", "late", args)
        assert (await ledger.execute("worker:desktop", "pickup", "late", args)).replayed
        [claim] = await ledger.run("system", lambda uow: uow.lane_claims())
        assert claim.lane == "next"
        assert claim.glob == "src/**"
        next_lane = await ledger.run("system", lambda uow: uow.find_lane("next"))
        assert next_lane
        assert next_lane.work_items == (f"{REPO}#1",)


@pytest.mark.parametrize("keep_policy", [True, False])
async def test_finished_lane_retains_the_item_until_the_worker_clears_its_veto(
    tmp_path: Path, keep_policy: bool
) -> None:
    clock = FixedClock()
    rows: dict[str, Pickup] = {}
    policy = ClaimPolicy(REPO, timedelta(hours=1), timedelta(minutes=2))
    args = {"lane": "a", "item": "#1", "waiting_on": ""}
    async with project(tmp_path, clock, rows, claim_policy=policy) as ledger:
        await start(ledger)
        row = await send(ledger, rows)
        assert await attempt(ledger, rows, row.message)
        await ledger.execute("worker:desktop", "lane_update", "hold", {**args, "unpushed": True})
        await pull(ledger, 1, state="open")
        await ledger.execute(
            "worker:desktop",
            "lane_ready",
            "ready",
            {"lane": "a", "head_sha": "a" * 40, "pr": 1, "checklist": []},
        )
        await pull(ledger, 1)
    async with project(
        tmp_path, clock, rows, claim_policy=policy if keep_policy else None
    ) as ledger:
        clock.advance(10)
        assert await attempt(ledger, rows, row.message)
        await ledger.execute("worker:desktop", "lane_update", "clear", {**args, "unpushed": False})
        clock.advance(5)
        assert await attempt(ledger, rows, row.message) is None


async def test_gap_uses_only_typed_heartbeat_despite_active_watcher(tmp_path: Path) -> None:
    clock = FixedClock()
    monitor = LaneMonitor("a", "desktop", clock.now())
    async with project(tmp_path, clock, {}) as ledger:
        await start(ledger)
        clock.advance(5)
        args = {"lane": "a", "item": f"{REPO}#1", "waiting_on": ""}
        await ledger.execute("worker:desktop", "lane_update", "beat", args)
        clock.advance(25)
        await ledger.execute(
            "worker:desktop", "lane_update", "other", {"lane": "a", "waiting_on": "heartbeat"}
        )
        monitor = await ledger.run("system", partial(check_heartbeat, monitor=monitor, window=GAP))
        assert not await items(ledger, WORKER_STOPPED.name)
        clock.advance(5)
        with ledger.watchers.waiting("worker:desktop"):
            await ledger.run("system", ledger.watchers.reconcile)
            monitor = await ledger.run(
                "system", partial(check_heartbeat, monitor=monitor, window=GAP)
            )
            assert not await items(ledger, "watcher_not_running")
        [episode] = await items(ledger, WORKER_STOPPED.name)
        assert episode.context["reason"] == "heartbeat_gap"
        assert episode.role == "orchestrator"
    async with project(tmp_path, clock, {}) as ledger:
        clock.advance(1)
        monitor = await ledger.run("system", partial(check_heartbeat, monitor=monitor, window=GAP))
        assert await items(ledger, WORKER_STOPPED.name) == [episode]
        await ledger.execute("worker:desktop", "lane_update", "fresh", args)
        monitor = await ledger.run("system", partial(check_heartbeat, monitor=monitor, window=GAP))
        assert not await items(ledger, WORKER_STOPPED.name)
        clock.advance(30)
        await ledger.run("system", partial(check_heartbeat, monitor=monitor, window=GAP))
        [new] = await items(ledger, WORKER_STOPPED.name)
        assert new.id != episode.id


@pytest.mark.parametrize("reason", ["crash", "safety_stop"])
async def test_structured_stop_is_immediate_and_recovery_allows_recurrence(
    tmp_path: Path, reason: str
) -> None:
    clock = FixedClock()
    monitor = LaneMonitor("a", "desktop", clock.now())
    async with project(tmp_path, clock, {}) as ledger:
        await start(ledger)
        with pytest.raises(LedgerError):
            await ledger.run("worker:relay", partial(report_worker, monitor=monitor, status=reason))
        with pytest.raises(LedgerError):
            await ledger.run(
                "worker:desktop",
                partial(report_worker, monitor=monitor, status="might have crashed"),
            )
        with ledger.watchers.waiting("worker:desktop"):
            monitor = await ledger.run(
                "worker:desktop", partial(report_worker, monitor=monitor, status=reason)
            )
        [episode] = await items(ledger, WORKER_STOPPED.name)
        assert episode.context["reason"] == reason
        await ledger.execute("orchestrator", "ack", "ack", {"item": episode.id})
        clock.advance(60)
        monitor = await ledger.run(
            "worker:desktop", partial(report_worker, monitor=monitor, status=reason)
        )
        monitor = await ledger.run("system", partial(check_heartbeat, monitor=monitor, window=GAP))
        snoozed = await ledger.run("system", lambda uow: uow.find_item(episode.id))
        assert snoozed
        assert snoozed.state == "snoozed"
        assert not await items(ledger, WORKER_STOPPED.name)
        monitor = await ledger.run(
            "worker:desktop", partial(report_worker, monitor=monitor, status="recovered")
        )
        monitor = await ledger.run("system", partial(check_heartbeat, monitor=monitor, window=GAP))
        assert not await items(ledger, WORKER_STOPPED.name)
        await ledger.run("worker:desktop", partial(report_worker, monitor=monitor, status=reason))
        [new] = await items(ledger, WORKER_STOPPED.name)
        assert new.id != episode.id
        assert await ledger.pending_action() is None


@pytest.mark.parametrize("reason", ["crash", "safety_stop"])
async def test_a_report_upgrades_the_gap_and_survives_later_heartbeats(
    tmp_path: Path, reason: str
) -> None:
    clock = FixedClock()
    monitor = LaneMonitor("a", "desktop", clock.now())
    async with project(tmp_path, clock, {}) as ledger:
        await start(ledger)
        clock.advance(30)
        monitor = await ledger.run("system", partial(check_heartbeat, monitor=monitor, window=GAP))
        [gap] = await items(ledger, WORKER_STOPPED.name)
        await ledger.execute("orchestrator", "ack", "gap", {"item": gap.id})
        assert not await items(ledger, WORKER_STOPPED.name)
        for status in (reason, "crash"):
            monitor = await ledger.run(
                "worker:desktop", partial(report_worker, monitor=monitor, status=status)
            )
        clock.advance(1)
        await ledger.execute(
            "worker:desktop", "lane_update", "fresh", {"lane": "a", "item": "#1", "waiting_on": ""}
        )
        await ledger.run("system", partial(check_heartbeat, monitor=monitor, window=GAP))
        [episode] = await items(ledger, WORKER_STOPPED.name)
        assert episode.id == gap.id
        assert episode.context["reason"] == reason


async def test_an_unrelated_release_preserves_independent_deadlines(tmp_path: Path) -> None:
    clock = FixedClock()
    rows: dict[str, Pickup] = {}
    async with project(tmp_path, clock, rows) as ledger:
        await start(ledger)
        await start(ledger, "relay", "other", "#2")
        path = {"lane": "other", "globs": ["src/**"]}
        await ledger.execute("worker:relay", "claim", "other", {**path, "reason": "other work"})
        first = await send(ledger, rows)
        clock.advance(5)
        second = await send(ledger, rows, "second")
        assert first.action_key != second.action_key
        await ledger.execute("worker:relay", "release", "release", path)
        clock.advance(5)
        await tick(ledger, rows)
        [miss] = await items(ledger)
        assert miss.subject_ref == first.message
        assert rows[second.message] == second
        clock.advance(5)
        await tick(ledger, rows)
        assert {item.subject_ref for item in await items(ledger)} == {first.message, second.message}


@pytest.mark.parametrize("worker", ["desktop", "relay"])
async def test_retry_cannot_follow_a_changed_destination(tmp_path: Path, worker: str) -> None:
    clock = FixedClock()
    rows: dict[str, Pickup] = {}
    async with project(tmp_path, clock, rows) as ledger:
        await start(ledger, worker)
        row = await send(ledger, rows)
        assert await attempt(ledger, rows, row.message)
    clock.advance(10)
    async with project(tmp_path, clock, rows) as ledger:
        await tick(ledger, rows)
        other = DeliveryRoute(ROUTES[worker].channel, "other")
        assert (
            await ledger.run(
                "system",
                partial(
                    reserve_delivery,
                    pickup=rows[row.message],
                    policy=POLICY,
                    routes={worker: other},
                    shared_workers=(),
                    lease_until=None,
                    board="fixture-board",
                ),
            )
            is None
        )
        if worker == "relay":
            assert (
                await ledger.run(
                    "system",
                    partial(
                        reserve_delivery,
                        pickup=rows[row.message],
                        policy=POLICY,
                        routes=ROUTES,
                        shared_workers=(),
                        lease_until=None,
                        board="other-board",
                    ),
                )
                is None
            )
        assert await attempt(ledger, rows, row.message)


async def test_safety_stop_blocks_an_urgent_retry_even_while_snoozed(tmp_path: Path) -> None:
    clock = FixedClock()
    rows: dict[str, Pickup] = {}
    async with project(tmp_path, clock, rows) as ledger:
        await start(ledger)
        row = await send(ledger, rows)
        assert await attempt(ledger, rows, row.message)
        monitor = LaneMonitor("a", "desktop", clock.now())
        await ledger.run(
            "worker:desktop", partial(report_worker, monitor=monitor, status="safety_stop")
        )
        [stop] = await items(ledger, WORKER_STOPPED.name)
        await ledger.execute("orchestrator", "ack", "handled", {"item": stop.id})
        clock.advance(10)
        await tick(ledger, rows)
        assert await attempt(ledger, rows, row.message) is None
        assert len(await items(ledger)) == 1


async def test_ordinary_send_and_board_ack_without_monitoring(tmp_path: Path) -> None:
    settings = tmp_path / "plotroom.toml"
    settings.write_text(
        f"""
data_dir = "data"
[projects.demo]
drain_session = "11111111-1111-4111-8111-111111111111"
[projects.demo.github]
repository = "{REPO}"
[projects.demo.workers.desktop]
claude_session = "22222222-2222-4222-8222-222222222222"
""",
        encoding="utf-8",
    )
    config = load_config(settings, {})
    assert config.github["demo"].api_url == "https://api.github.com"
    routes = config.delivery_routes["demo"]
    clock = FixedClock()
    config.data_dir.mkdir()
    store = SqliteStore("demo", config.data_dir)
    await store.migrate()
    catalog = build_catalog(config.workers["demo"], github_repository=REPO, delivery_routes=routes)
    ledger = Ledger(
        store,
        catalog,
        clock,
        github_repository=REPO,
        drain_enabled=True,
        watcher_roles=config.watchers["demo"],
    )
    ledger.start()
    try:
        runner = ProjectRuntime(
            ledger,
            clock,
            tick_seconds=config.tick_seconds,
            action_attempts=2,
            delivery_routes=routes,
        )
        await start(ledger)
        await ledger.execute(
            "worker:desktop", "lane_update", "waiting", {"lane": "a", "waiting_on": "orchestrator"}
        )
        [waiting] = await items(ledger, "lane_waiting")
        await ledger.execute("orchestrator", "ack", "handled", {"item": waiting.id})
        await trigger(ledger, "normal", {"send": {"worker": "desktop", "text": "ordinary"}})
        await pull(ledger, 1)
        assert await runner.run_one_action()
        lease = (await drain(ledger, "outbox_lease", "lease"))["lease"]
        assert lease["text"] == "ordinary"
        await drain(ledger, "outbox_done", "done", act_id=lease["act_id"])
        clock.advance(300)
        assert await runner.tick_if_due()
        assert not await items(ledger)
        assert not await items(ledger, WORKER_STOPPED.name)
        assert not await items(ledger, "lane_waiting")
        assert not await runner.run_one_action()
        assert {item.context["role"] for item in await items(ledger, "watcher_not_running")} == {
            "orchestrator",
            "clerk",
            "drain",
        }
        with ledger.watchers.waiting("drain"):
            clock.advance(config.tick_seconds)
            assert await runner.tick_if_due()
        assert {item.context["role"] for item in await items(ledger, "watcher_not_running")} == {
            "orchestrator",
            "clerk",
        }
    finally:
        await ledger.stop()
        await store.close()
