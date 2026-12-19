"""Stopped-worker episodes are independent of the number of clients waiting for changes."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from plotroom.core.events import LedgerError, format_time
from plotroom.core.issue_refs import issue_key
from plotroom.core.next_items import ItemKind

if TYPE_CHECKING:
    from plotroom.core.claim_release import ClaimEvidence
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
        or uow.role not in ("orchestrator", f"worker:{monitor.worker}")
    ):
        raise LedgerError("forbidden", "a worker can only report its own current lane")
    if status == "recovered":
        await uow.clear_item(WORKER_STOPPED.name, monitor.lane)
        return replace(monitor, since=uow.now())
    if status not in ("crash", "safety_stop"):
        raise LedgerError("invalid", "expected crash, safety_stop or recovered")
    await _stop(uow, monitor, status)
    return monitor


async def check_heartbeat(
    uow: UnitOfWork,
    monitor: LaneMonitor,
    window: timedelta,
    *,
    evidence: ClaimEvidence | None = None,
) -> LaneMonitor:
    """Only a typed heartbeat for an assigned item can end a gap.

    An explicit crash or safety stop requires an explicit recovery report.
    """
    lane = await uow.find_lane(monitor.lane)
    if lane is None or lane.state == "archived" or lane.worker != monitor.worker:
        await uow.clear_item(WORKER_STOPPED.name, monitor.lane)
        return monitor
    evidence = evidence or await uow.activity.claim_evidence()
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


async def worker_status(uow: UnitOfWork, args: dict[str, Any]) -> dict[str, Any]:
    lane = await uow.find_lane(args["lane"])
    if lane is None:
        raise LedgerError("not_found", "unknown lane")
    monitor = LaneMonitor(lane.id, lane.worker, uow.now())
    monitor = await report_worker(uow, monitor, args["status"])
    if args["status"] == "recovered" and uow.pickup:
        await uow.pickups.resume(lane.id, uow.now(), uow.pickup.policy.retries)
        if uow.pickup.policy.heartbeat and lane.work_items:
            await uow.pickups.save_monitor(monitor)
    return {"lane": lane.id, "status": args["status"]}


async def monitor_lanes(uow: UnitOfWork) -> None:
    """Start a new watch once and reuse the same typed evidence for the whole sweep."""
    window = uow.pickup.policy.heartbeat if uow.pickup else None
    previous = {monitor.lane: monitor for monitor in await uow.pickups.monitors()}
    stops = await uow.active_items(WORKER_STOPPED.name)
    if not window and not previous and not stops:
        return
    active = {lane.id: lane for lane in await uow.active_lanes()}
    watched = {lane.id for lane in active.values() if window and lane.work_items}
    for lane in previous.keys() - watched:
        await uow.pickups.remove_monitor(lane)
    for stop in stops:
        if stop.subject_ref not in active or (
            stop.subject_ref not in watched and stop.context["reason"] == "heartbeat_gap"
        ):
            await uow.clear_item(WORKER_STOPPED.name, stop.subject_ref)
    if not window:
        return
    evidence = await uow.activity.claim_evidence()
    for lane in active.values():
        if not lane.work_items:
            continue
        monitor = previous.get(lane.id) or LaneMonitor(lane.id, lane.worker, uow.now())
        updated = await check_heartbeat(uow, monitor, window, evidence=evidence)
        if previous.get(lane.id) != updated:
            await uow.pickups.save_monitor(updated)
