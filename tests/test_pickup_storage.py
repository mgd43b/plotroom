"""Deadline ticks, delivery leases and worker health through the migrated ledger."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from drain_standin import DrainStandIn
from fakes import FixedClock
from plotroom.app.runtime import ProjectRuntime
from plotroom.core.actions import SWITCHBOARD_SEND, Action
from plotroom.core.ledger import Ledger
from plotroom.core.pickup_stops import WORKER_STOPPED
from test_pickup import GAP, POLICY, items, project, send, start, stored, tick
from test_trigger_actions import ROUTES, runtime


async def lease(ledger: Ledger, worker: str, request: str) -> dict[str, Any] | None:
    if worker == "desktop":
        receipt = await ledger.execute("drain", "outbox_lease", request, {})
    else:
        receipt = await ledger.execute(
            "bridge", "bridge_lease", request, {"board": "fixture-board"}
        )
    return receipt.result["lease"]


@pytest.mark.parametrize("worker", ["relay", "desktop"])
@pytest.mark.parametrize("expire", [False, True])
async def test_completed_and_expired_leases_obey_one_limit_after_restart(
    tmp_path: Path, worker: str, expire: bool
) -> None:
    clock = FixedClock()
    receiver = DrainStandIn()
    acts: set[str] = set()
    for step in range(4):
        async with project(tmp_path, clock, bridged=True) as ledger:
            if step == 0:
                await start(ledger, worker)
                await send(ledger)
                if worker == "desktop":
                    assert await runtime(ledger, clock).run_one_action()
            else:
                clock.advance(61 if expire else 10)
                await tick(ledger)
                await tick(ledger)
                assert len(await items(ledger)) == 1
            row = await send(ledger)
            current = await lease(ledger, worker, str(step))
            if step == 3:
                assert current is None
                assert row.attempts == 3
                assert not await items(ledger, "failed_action")
                break
            assert current
            assert current["action_key"] == row.action_key
            assert current["act_id"] not in acts
            acts.add(current["act_id"])
            assert await lease(ledger, worker, f"busy-{step}") is None
            if worker == "desktop":
                receiver.deliver(current)
            if not expire:
                role, command = (
                    ("drain", "outbox_done") if worker == "desktop" else ("bridge", "bridge_done")
                )
                await ledger.execute(role, command, str(step), {"act_id": current["act_id"]})
    assert len(acts) == 3
    if worker == "desktop":
        assert len(receiver.deliveries) == 1


@pytest.mark.parametrize("worker", ["relay", "desktop"])
async def test_late_pickup_cancels_queued_redelivery(tmp_path: Path, worker: str) -> None:
    clock = FixedClock()
    async with project(tmp_path, clock, bridged=True) as ledger:
        await start(ledger, worker)
        row = await send(ledger)
        if worker == "desktop":
            assert await runtime(ledger, clock).run_one_action()
        first = await lease(ledger, worker, "first")
        assert first
        clock.advance(61)
        await tick(ledger)
        await ledger.execute(
            f"worker:{worker}", "pickup", "late", {"lane": "a", "message": row.message}
        )
    async with project(tmp_path, clock, bridged=True) as ledger:
        await tick(ledger)
        assert await lease(ledger, worker, "next") is None
        assert (await stored(ledger, row.message)).attempts == 1
        assert (await items(ledger))[0].context["proposal"] is None


async def test_lost_local_relay_response_does_not_spin_or_duplicate_effect(tmp_path: Path) -> None:
    clock = FixedClock()
    calls: list[str] = []
    effects: dict[str, str] = {}

    async def relay(action: Action) -> None:
        calls.append(action.key)
        assert effects.setdefault(action.key, action.payload["body"]) == action.payload["body"]
        raise TimeoutError

    for step in range(4):
        async with project(tmp_path, clock) as ledger:
            runner = ProjectRuntime(
                ledger,
                clock,
                tick_seconds=5,
                action_attempts=1,
                delivery_routes=ROUTES,
                handlers={SWITCHBOARD_SEND: relay},
            )
            if step == 0:
                await start(ledger, "relay")
            else:
                clock.advance(10)
                assert await runner.tick_if_due()
                assert len(await items(ledger)) == 1
            row = await send(ledger)
            assert await runner.run_one_action() == (step < 3)
            assert not await runner.run_one_action()
            assert calls == [row.action_key] * min(step + 1, 3)
            assert not await items(ledger, "failed_action")
    assert len(effects) == 1


async def test_tick_exposes_both_conditions_and_keeps_protected_claim(tmp_path: Path) -> None:
    clock = FixedClock()
    policy = replace(POLICY, heartbeat=GAP)
    async with project(tmp_path, clock, policy=policy) as ledger:
        await start(ledger)
        await send(ledger)
        await ledger.execute(
            "worker:desktop", "claim", "claim", {"lane": "a", "globs": ["src/**"], "reason": "work"}
        )
    async with project(tmp_path, clock, policy=policy) as ledger:
        runner = runtime(ledger, clock)
        clock.advance(60)
        with ledger.watchers.waiting("worker:desktop"):
            assert await runner.tick_if_due()
        [stop] = await items(ledger, WORKER_STOPPED.name)
        assert stop.context["reason"] == "heartbeat_gap"
        assert len(await items(ledger)) == 1
        assert not await items(ledger, "watcher_not_running")
        [claim] = await ledger.run("system", lambda uow: uow.lane_claims())
        assert claim.lane == "a"
        assert claim.glob == "src/**"
        clock.advance(59)
        await ledger.execute(
            "worker:desktop", "lane_update", "beat", {"lane": "a", "waiting_on": "", "item": "#1"}
        )
        clock.advance(1)
        assert await runner.tick_if_due()
        assert not await items(ledger, WORKER_STOPPED.name)


@pytest.mark.parametrize("worker", ["desktop", "relay"])
async def test_pickup_allows_live_completion_but_prevents_lease_replay(
    tmp_path: Path, worker: str
) -> None:
    clock = FixedClock()
    async with project(tmp_path, clock, bridged=True) as ledger:
        await start(ledger, worker)
        row = await send(ledger)
        if worker == "desktop":
            assert await runtime(ledger, clock).run_one_action()
        first = await lease(ledger, worker, "same")
        assert first
        clock.advance(5)
        replay = await lease(ledger, worker, "same")
        assert replay
        assert replay["act_id"] == first["act_id"]
        if worker == "relay":
            assert replay["lease_seconds"] == 55
        await ledger.execute(
            f"worker:{worker}", "pickup", "picked", {"message": row.message, "lane": "a"}
        )
        assert await lease(ledger, worker, "same") is None
        role, command = (
            ("drain", "outbox_done") if worker == "desktop" else ("bridge", "bridge_done")
        )
        result = await ledger.execute(role, command, "done", {"act_id": first["act_id"]})
        assert result.result["state"] == "done"
        assert (await stored(ledger, row.message)).attempts == 1


async def test_local_sender_defers_to_live_bridge_lease(tmp_path: Path) -> None:
    clock = FixedClock()
    calls: list[str] = []

    async def relay(action: Action) -> None:
        calls.append(action.key)

    async with project(tmp_path, clock, bridged=True) as ledger:
        await start(ledger, "relay")
        row = await send(ledger)
        assert await lease(ledger, "relay", "first")
    async with project(tmp_path, clock) as ledger:
        clock.advance(10)
        await tick(ledger)
        runner = runtime(ledger, clock, {SWITCHBOARD_SEND: relay})
        assert not await runner.run_one_action()
        assert not calls
        clock.advance(51)
        assert await runner.run_one_action()
        assert calls == [row.action_key]


async def test_deliver_after_a_blocked_first_attempt_recovers(tmp_path: Path) -> None:
    clock = FixedClock()
    async with project(tmp_path, clock) as ledger:
        await start(ledger)
        row = await send(ledger)
        await ledger.execute(
            "orchestrator", "worker_status", "stop", {"lane": "a", "status": "safety_stop"}
        )
        runner = runtime(ledger, clock)
        assert await runner.run_one_action()
        clock.advance(10)
        await tick(ledger)
        assert not await lease(ledger, "desktop", "blocked")
        await ledger.execute(
            "orchestrator", "worker_status", "recover", {"lane": "a", "status": "recovered"}
        )
        clock.advance(5)
        await tick(ledger)
        assert await runner.run_one_action()
        current = await lease(ledger, "desktop", "next")
        assert current
        assert current["action_key"] == row.action_key


async def test_removing_settings_retires_gaps_but_preserves_explicit_stops_and_misses(
    tmp_path: Path,
) -> None:
    from test_trigger_actions import open_ledger

    clock = FixedClock()
    async with project(tmp_path, clock, policy=replace(POLICY, heartbeat=GAP)) as ledger:
        await start(ledger)
        await start(ledger, "relay", "b", "#2")
        await send(ledger)
        await ledger.execute(
            "orchestrator", "worker_status", "stop", {"lane": "b", "status": "safety_stop"}
        )
        runner = runtime(ledger, clock)
        clock.advance(60)
        assert await runner.tick_if_due()
        assert len(await items(ledger, WORKER_STOPPED.name)) == 2
    async with open_ledger(tmp_path, clock) as ledger:
        await ledger.initialize_overlaps()
        [miss] = await items(ledger)
        await ledger.execute("orchestrator", "ack", "miss", {"item": miss.id})
        [stop] = await items(ledger, WORKER_STOPPED.name)
        assert stop.context["reason"] == "safety_stop"
        assert not await ledger.run("system", lambda uow: uow.pickups.monitors())
        await ledger.execute("orchestrator", "ack", "stop", {"item": stop.id})


async def test_settling_archive_retires_stop_without_waiting_for_tick(tmp_path: Path) -> None:
    from test_checklist_lifecycle import LANE, STEPS, prepare
    from test_trigger_actions import pull

    async with project(tmp_path, FixedClock(), policy=replace(POLICY, heartbeat=GAP)) as ledger:
        await prepare(ledger, STEPS)
        await pull(ledger, 1)
        await ledger.execute(
            "orchestrator", "worker_status", "stop", {"lane": LANE, "status": "crash"}
        )
        assert len(await items(ledger, WORKER_STOPPED.name)) == 1
        await ledger.execute(
            "orchestrator", "lane_archive_settle", "settled", {"lane": LANE, "reason": "obsolete"}
        )
        assert not await items(ledger, WORKER_STOPPED.name)
        assert not await ledger.run("system", lambda uow: uow.pickups.monitors())


async def test_losing_last_assignment_retires_gap_without_waiting_for_tick(tmp_path: Path) -> None:
    from plotroom.core.lanes import save_lane_items
    from plotroom.core.unit_of_work import UnitOfWork

    async def release_last(uow: UnitOfWork) -> None:
        lane = await uow.find_lane("a")
        assert lane is not None
        await save_lane_items(uow, lane, ())

    clock = FixedClock()
    async with project(tmp_path, clock, policy=replace(POLICY, heartbeat=GAP)) as ledger:
        await start(ledger)
        runner = runtime(ledger, clock)
        clock.advance(60)
        assert await runner.tick_if_due()
        assert len(await items(ledger, WORKER_STOPPED.name)) == 1
        await ledger.run("system", release_last)
        assert not await items(ledger, WORKER_STOPPED.name)
        assert not await ledger.run("system", lambda uow: uow.pickups.monitors())


@pytest.mark.parametrize("charged", [False, True])
async def test_missed_pickups_leave_the_scan_until_sibling_archives(
    tmp_path: Path, charged: bool
) -> None:
    clock = FixedClock()
    async with project(tmp_path, clock) as ledger:
        await start(ledger)
        row = await send(ledger)
        runner = runtime(ledger, clock)
        if charged:
            assert await runner.run_one_action()
            first = await lease(ledger, "desktop", "first")
            assert first
            await ledger.execute("drain", "outbox_done", "completed", {"act_id": first["act_id"]})
        await start(ledger, "desktop", "sibling", "#2")
        if not charged:
            assert await runner.run_one_action()
        clock.advance(10)
        await tick(ledger)
        assert len(await items(ledger)) == 1
        clock.advance(3600)
        assert not await ledger.run(
            "system", lambda uow: uow.pickups.due(clock.now(), POLICY.retries)
        )
        assert not await lease(ledger, "desktop", "blocked")
    async with project(tmp_path, clock) as ledger:
        await ledger.execute("orchestrator", "lane_archive", "archive", {"lane": "sibling"})
        await tick(ledger)
        if not charged:
            assert await runtime(ledger, clock).run_one_action()
        current = await lease(ledger, "desktop", "resumed")
        assert current
        assert current["action_key"] == row.action_key
        assert (await stored(ledger, row.message)).attempts == 1 + int(charged)


async def test_shared_route_never_repeatedly_scans_a_miss(tmp_path: Path) -> None:
    clock = FixedClock()
    async with project(tmp_path, clock, shared=frozenset({"desktop"})) as ledger:
        await start(ledger)
        await send(ledger)
        assert await runtime(ledger, clock).run_one_action()
        clock.advance(10)
        await tick(ledger)
        clock.advance(3600)
        assert not await ledger.run(
            "system", lambda uow: uow.pickups.due(clock.now(), POLICY.retries)
        )
        assert len(await items(ledger)) == 1


@pytest.mark.parametrize("worker", ["relay", "desktop"])
async def test_completion_after_miss_keeps_next_retry(tmp_path: Path, worker: str) -> None:
    clock = FixedClock()
    async with project(tmp_path, clock, bridged=True) as ledger:
        await start(ledger, worker)
        row = await send(ledger)
        if worker == "desktop":
            assert await runtime(ledger, clock).run_one_action()
        first = await lease(ledger, worker, "initial")
        assert first
        clock.advance(10)
        await tick(ledger)
        assert not await lease(ledger, worker, "busy")
        role, command = (
            ("drain", "outbox_done") if worker == "desktop" else ("bridge", "bridge_done")
        )
        await ledger.execute(role, command, "done", {"act_id": first["act_id"]})
        clock.advance(5)
        await tick(ledger)
        retry = await lease(ledger, worker, "retry")
        assert retry
        assert retry["action_key"] == row.action_key
