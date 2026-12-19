"""Pickup deadlines and monitor baselines inside the project writer's transaction."""

import json
from datetime import datetime
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

from plotroom.core.events import format_time
from plotroom.core.pickup import Pickup
from plotroom.core.pickup_stops import LaneMonitor
from plotroom.core.trigger_actions import DeliveryRoute


def _pickup(row: Row[Any]) -> Pickup:
    return Pickup(
        message=row.message,
        lane=row.lane,
        worker=row.worker,
        items=tuple(json.loads(row.items)),
        deadline=datetime.fromisoformat(row.deadline),
        action_key=row.action_key,
        repository=row.repository,
        route=DeliveryRoute(row.channel, row.destination) if row.channel else None,
        board=row.board,
        attempts=row.attempts,
        retry_at=datetime.fromisoformat(row.retry_at) if row.retry_at else None,
        picked_up_at=datetime.fromisoformat(row.picked_up_at) if row.picked_up_at else None,
        miss_item=row.miss_item,
    )


async def find_message(connection: AsyncConnection, message: str) -> Pickup | None:
    row = (
        await connection.execute(
            text("SELECT * FROM urgent_pickups WHERE message=:message"), {"message": message}
        )
    ).one_or_none()
    return _pickup(row) if row else None


async def find_action(connection: AsyncConnection, key: str) -> Pickup | None:
    row = (
        await connection.execute(
            text("SELECT * FROM urgent_pickups WHERE action_key=:key"), {"key": key}
        )
    ).one_or_none()
    return _pickup(row) if row else None


async def due(connection: AsyncConnection, now: datetime, retries: int) -> list[Pickup]:
    """The first miss is due even when delivery is blocked or no attempts remain."""
    rows = await connection.execute(
        text("""
            SELECT * FROM urgent_pickups
            WHERE picked_up_at IS NULL AND deadline <= :now
              AND (miss_item IS NULL OR (retry_at <= :now AND attempts <= :retries))
            ORDER BY deadline, message
        """),
        {"now": format_time(now), "retries": retries},
    )
    return [_pickup(row) for row in rows]


async def save_pickup(connection: AsyncConnection, pickup: Pickup) -> None:
    await connection.execute(
        text("""
            INSERT INTO urgent_pickups (
                message, lane, worker, items, deadline, action_key, repository, channel,
                destination, board, attempts, retry_at, picked_up_at, miss_item
            ) VALUES (
                :message, :lane, :worker, :items, :deadline, :key, :repository, :channel,
                :destination, :board, :attempts, :retry, :picked_up, :miss
            ) ON CONFLICT(message) DO UPDATE SET
                attempts=excluded.attempts, retry_at=excluded.retry_at,
                picked_up_at=excluded.picked_up_at, miss_item=excluded.miss_item
        """),
        {
            "message": pickup.message,
            "lane": pickup.lane,
            "worker": pickup.worker,
            "items": json.dumps(pickup.items),
            "deadline": format_time(pickup.deadline),
            "key": pickup.action_key,
            "repository": pickup.repository,
            "channel": pickup.route.channel if pickup.route else None,
            "destination": pickup.route.destination if pickup.route else None,
            "board": pickup.board,
            "attempts": pickup.attempts,
            "retry": format_time(pickup.retry_at) if pickup.retry_at else None,
            "picked_up": format_time(pickup.picked_up_at) if pickup.picked_up_at else None,
            "miss": pickup.miss_item,
        },
    )


async def monitors(connection: AsyncConnection) -> list[LaneMonitor]:
    rows = await connection.execute(text("SELECT * FROM lane_monitors ORDER BY lane"))
    return [LaneMonitor(row.lane, row.worker, datetime.fromisoformat(row.since)) for row in rows]


async def save_monitor(connection: AsyncConnection, monitor: LaneMonitor) -> None:
    await connection.execute(
        text("""
            INSERT INTO lane_monitors (lane, worker, since) VALUES (:lane, :worker, :since)
            ON CONFLICT(lane) DO UPDATE SET worker=excluded.worker, since=excluded.since
        """),
        {"lane": monitor.lane, "worker": monitor.worker, "since": format_time(monitor.since)},
    )
