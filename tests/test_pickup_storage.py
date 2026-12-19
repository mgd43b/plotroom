"""Isolated schema fixture until the train migration lands."""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import create_async_engine

from fakes import FixedClock
from plotroom.adapters.store_sqlite import pickup_sql
from plotroom.core.pickup import Pickup
from plotroom.core.pickup_stops import LaneMonitor
from plotroom.core.trigger_actions import DeliveryRoute


@pytest.mark.parametrize(
    "route", [None, DeliveryRoute("claude", "session"), DeliveryRoute("switchboard", "peer")]
)
async def test_reopen_preserves_identity_and_only_due_messages_return(
    tmp_path: Path, route: DeliveryRoute | None
) -> None:
    clock = FixedClock()
    url = URL.create("sqlite+aiosqlite", database=str(tmp_path / "project.db"))
    engine = create_async_engine(url)
    deadline = clock.now() + timedelta(seconds=10)
    monitor = LaneMonitor("lane", "worker", clock.now())
    row = Pickup(
        "first",
        monitor.lane,
        monitor.worker,
        ("#1", "ticket"),
        deadline,
        "first-key",
        "sample/project",
        route,
        "board" if route and route.channel == "switchboard" else None,
    )
    later = replace(
        row, message="second", action_key="second-key", deadline=deadline + timedelta(days=1)
    )
    try:
        async with engine.begin() as connection:
            await connection.exec_driver_sql("""
                CREATE TABLE urgent_pickups (
                    message TEXT PRIMARY KEY, lane TEXT, worker TEXT, items TEXT,
                    deadline TEXT, action_key TEXT UNIQUE, repository TEXT, channel TEXT,
                    destination TEXT, board TEXT, attempts INTEGER, retry_at TEXT,
                    picked_up_at TEXT, miss_item TEXT
                )
            """)
            await connection.exec_driver_sql("""
                CREATE TABLE lane_monitors (lane TEXT PRIMARY KEY, worker TEXT, since TEXT)
            """)
            await pickup_sql.save_monitor(connection, monitor)
            await pickup_sql.save_pickup(connection, row)
            await pickup_sql.save_pickup(connection, later)
            assert not await pickup_sql.due(connection, clock.now(), 1)
        await engine.dispose()
        async with engine.begin() as connection:
            assert await pickup_sql.monitors(connection) == [monitor]
            assert await pickup_sql.find_message(connection, row.message) == row
            assert await pickup_sql.find_action(connection, row.action_key) == row
            assert await pickup_sql.find_action(connection, "ordinary") is None
            clock.advance(10)
            assert await pickup_sql.due(connection, clock.now(), 1) == [row]
            row = replace(
                row, attempts=1, retry_at=clock.now() + timedelta(seconds=10), miss_item="item"
            )
            await pickup_sql.save_pickup(connection, row)
            assert not await pickup_sql.due(connection, clock.now(), 1)
        await engine.dispose()
        async with engine.begin() as connection:
            clock.advance(10)
            assert await pickup_sql.due(connection, clock.now(), 1) == [row]
            assert not await pickup_sql.due(connection, clock.now(), 0)
            row = replace(row, picked_up_at=clock.now(), retry_at=None)
            await pickup_sql.save_pickup(connection, row)
            assert not await pickup_sql.due(connection, clock.now(), 1)
            assert await pickup_sql.find_message(connection, row.message) == row
            assert await pickup_sql.find_message(connection, later.message) == later
    finally:
        await engine.dispose()
