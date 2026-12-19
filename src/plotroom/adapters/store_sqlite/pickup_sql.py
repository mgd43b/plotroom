"""Pickup deadlines and monitor baselines inside the project writer's transaction."""

import json
from collections.abc import Callable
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


class SqlitePickups:
    def __init__(self, live: Callable[[], AsyncConnection]) -> None:
        self._live = live

    async def find_message(self, message: str) -> Pickup | None:
        row = (
            await self._live().execute(
                text("SELECT * FROM urgent_pickups WHERE message=:message"), {"message": message}
            )
        ).one_or_none()
        return _pickup(row) if row else None

    async def find_action(self, key: str) -> Pickup | None:
        row = (
            await self._live().execute(
                text("SELECT * FROM urgent_pickups WHERE action_key=:key"), {"key": key}
            )
        ).one_or_none()
        return _pickup(row) if row else None

    async def due(self, now: datetime, retries: int) -> list[Pickup]:
        """The first miss is due even when delivery is blocked or no attempts remain."""
        rows = await self._live().execute(
            text("""
                SELECT * FROM urgent_pickups
                WHERE picked_up_at IS NULL AND deadline <= :now
                  AND (miss_item IS NULL OR retry_at IS NOT NULL)
                  AND (miss_item IS NULL OR (retry_at <= :now AND attempts <= :retries))
                ORDER BY deadline, message
            """),
            {"now": format_time(now), "retries": retries},
        )
        return [_pickup(row) for row in rows]

    async def save_pickup(self, pickup: Pickup) -> None:
        await self._live().execute(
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

    async def monitors(self) -> list[LaneMonitor]:
        rows = await self._live().execute(text("SELECT * FROM lane_monitors ORDER BY lane"))
        return [
            LaneMonitor(row.lane, row.worker, datetime.fromisoformat(row.since)) for row in rows
        ]

    async def save_monitor(self, monitor: LaneMonitor) -> None:
        await self._live().execute(
            text("""
                INSERT INTO lane_monitors (lane, worker, since) VALUES (:lane, :worker, :since)
                ON CONFLICT(lane) DO UPDATE SET worker=excluded.worker, since=excluded.since
            """),
            {"lane": monitor.lane, "worker": monitor.worker, "since": format_time(monitor.since)},
        )

    async def remove_monitor(self, lane: str) -> None:
        await self._live().execute(
            text("DELETE FROM lane_monitors WHERE lane=:lane"), {"lane": lane}
        )

    async def live_lease(self, key: str, lease: str, now: datetime) -> bool:
        result = await self._live().execute(
            text("""
                SELECT 1 FROM actions WHERE action_key=:key AND state='pending'
                  AND json_extract(payload, '$._bridge_lease.id')=:lease
                  AND json_extract(payload, '$._bridge_lease.expires')>:now
                UNION ALL
                SELECT 1 FROM claude_outbox WHERE action_key=:key AND done=0
                  AND lease_id=:lease AND expires_at>:now
            """),
            {"key": key, "lease": lease, "now": format_time(now)},
        )
        return result.first() is not None

    async def cancel(self, key: str, now: datetime) -> None:
        """Retire queued retries but let a current sender acknowledge its lease."""
        params = {"key": key, "now": format_time(now)}
        await self._live().execute(
            text("""UPDATE actions SET state='done' WHERE action_key=:key AND state='pending'
                    AND coalesce(json_extract(payload, '$._bridge_lease.expires'), '')<=:now"""),
            params,
        )
        await self._live().execute(
            text("""UPDATE claude_outbox SET done=1 WHERE action_key=:key AND done=0
                    AND (expires_at IS NULL OR expires_at<=:now)"""),
            params,
        )

    async def resume(self, lane: str, now: datetime, retries: int) -> None:
        """Reconsider a paused lane once on recovery or removal of a competing binding."""
        await self._live().execute(
            text("""
                UPDATE urgent_pickups SET retry_at=:now
                WHERE lane=:lane AND picked_up_at IS NULL AND miss_item IS NOT NULL
                  AND retry_at IS NULL AND attempts<=:retries AND channel IS NOT NULL
            """),
            {"lane": lane, "now": format_time(now), "retries": retries},
        )

    async def requeue(self, key: str, seq: int) -> bool:
        """Wake only a completed delivery. A pending or leased row already owns the key."""
        outbox = await self._live().execute(
            text("""
                UPDATE claude_outbox SET done=0, seq=:seq, lease_id=NULL, expires_at=NULL
                WHERE action_key=:key AND done=1 RETURNING action_key
            """),
            {"key": key, "seq": seq},
        )
        if outbox.first() is not None:
            return True
        action = await self._live().execute(
            text("""
                UPDATE actions SET state='pending'
                WHERE action_key=:key AND state='done'
                  AND NOT EXISTS (SELECT 1 FROM claude_outbox WHERE action_key=:key)
                RETURNING action_key
            """),
            {"key": key},
        )
        return action.first() is not None
