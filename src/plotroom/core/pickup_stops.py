"""Stopped-worker episodes are independent of the number of clients waiting for changes."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from plotroom.core.events import LedgerError, format_time
from plotroom.core.issue_refs import issue_key
from plotroom.core.next_items import ItemKind

if TYPE_CHECKING:
    from plotroom.core.unit_of_work import UnitOfWork


WORKER_STOPPED = ItemKind(
    "worker_stopped", 10, True, ("Check the stopped worker and arrange recovery",)
)
_SEVERITY = {"heartbeat_gap": 0, "crash": 1, "safety_stop": 2}


@dataclass(frozen=True)
class LaneMonitor:
    lane: str
    worker: str
    since: datetime


async def _stop(uow: UnitOfWork, monitor: LaneMonitor, reason: str) -> None:
    """Keep one occurrence through repeated ticks, reports and board acknowledgments."""
    item = await uow.active_item(WORKER_STOPPED.name, monitor.lane)
    if item is not None and _SEVERITY[reason] <= _SEVERITY[item.context["reason"]]:
        return
    # A new, more serious condition wakes a snoozed item without opening a second episode.
    await uow.raise_item(
        WORKER_STOPPED.name,
        monitor.lane,
        "orchestrator",
        {
            "lane": monitor.lane,
            "worker": monitor.worker,
            "reason": reason,
            "stopped_at": item.context["stopped_at"] if item else format_time(uow.now()),
        },
    )


async def report_worker(uow: UnitOfWork, monitor: LaneMonitor, status: str) -> LaneMonitor:
    """Handle an authenticated, lane-scoped report in the command transaction."""
    lane = await uow.find_lane(monitor.lane)
    if (
        lane is None
        or lane.state == "archived"
        or lane.worker != monitor.worker
        or uow.role != f"worker:{monitor.worker}"
    ):
        raise LedgerError("forbidden", "a worker can only report its own current lane")
    if status == "recovered":
        await uow.clear_item(WORKER_STOPPED.name, monitor.lane)
        return replace(monitor, since=uow.now())
    if status not in ("crash", "safety_stop"):
        raise LedgerError("invalid", "expected crash, safety_stop or recovered")
    await _stop(uow, monitor, status)
    return monitor


async def check_heartbeat(uow: UnitOfWork, monitor: LaneMonitor, window: timedelta) -> LaneMonitor:
    """Only a typed heartbeat for an assigned item can end a gap.

    An explicit crash or safety stop requires an explicit recovery report.
    """
    lane = await uow.find_lane(monitor.lane)
    if lane is None or lane.state == "archived" or lane.worker != monitor.worker:
        await uow.clear_item(WORKER_STOPPED.name, monitor.lane)
        return monitor
    evidence = await uow.activity.claim_evidence()
    items = evidence.items.get(lane.id, {})
    latest = monitor.since
    for ref in lane.work_items:
        work = items.get(issue_key(uow.activity_repository, ref))
        if (
            work
            and work.repository == uow.activity_repository
            and work.worker == lane.worker
            and work.heartbeat_at
        ):
            latest = max(latest, work.heartbeat_at)
    if latest > monitor.since:
        active = await uow.active_item(WORKER_STOPPED.name, lane.id)
        if active and active.context["reason"] == "heartbeat_gap":
            await uow.clear_item(WORKER_STOPPED.name, lane.id)
        monitor = replace(monitor, since=latest)
    if uow.now() >= monitor.since + window:
        await _stop(uow, monitor, "heartbeat_gap")
    return monitor
