"""Urgent delivery and explicit pickup, folded inside one project's writer.

The caller saves each returned pickup with its board changes or lease. Only a worker
receipt can set picked_up_at. Transport completion does not enter this state machine.
"""

import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid7

from plotroom.core.claim_release import held_assignments
from plotroom.core.events import Event, LedgerError, format_time
from plotroom.core.issue_refs import issue_key
from plotroom.core.lanes import lane_finished, owns_lane
from plotroom.core.next_items import ItemKind
from plotroom.core.pickup_stops import WORKER_STOPPED
from plotroom.core.roles import OwnershipView
from plotroom.core.trigger_actions import SEND, DeliveryRoute

if TYPE_CHECKING:
    from plotroom.core.lanes import Lane
    from plotroom.core.unit_of_work import UnitOfWork


MISSED_PICKUP = ItemKind(
    "missed_pickup", 10, False, ("Review the missed pickup and decide whether to reassign",)
)


@dataclass(frozen=True)
class PickupPolicy:
    window: timedelta
    retries: int
    retry_interval: timedelta

    def __post_init__(self) -> None:
        if self.window <= timedelta() or self.retry_interval <= timedelta() or self.retries < 0:
            raise ValueError("pickup intervals must be positive and retries nonnegative")


@dataclass(frozen=True)
class Pickup:
    message: str
    lane: str
    worker: str
    items: tuple[str, ...]
    deadline: datetime
    action_key: str
    repository: str | None
    route: DeliveryRoute | None
    board: str | None
    attempts: int = 0
    retry_at: datetime | None = None
    picked_up_at: datetime | None = None
    miss_item: str | None = None


async def owns_worker_lane(
    view: OwnershipView, args: dict[str, Any], *, shared_workers: Collection[str]
) -> bool:
    """Use as the worker WriterRule so recorded targets are checked even on replay."""
    if not await owns_lane(view, args):
        return False
    # A declared shared token with just one lane can still have an unbound old client.
    if view.scope is None and view.role.removeprefix("worker:") in shared_workers:
        raise LedgerError("forbidden", "a shared worker requires a lane binding")
    return True


async def _holds(uow: UnitOfWork, lane: Lane, items: tuple[str, ...]) -> bool:
    """Apply lane_start eligibility to the original work, including finished checklists."""
    if not items:
        return not await lane_finished(uow, lane.id)
    if uow.claim_policy:
        holders = await held_assignments(uow, uow.claim_policy)
        return all(holders.get(key) == [lane.id] for key in items)
    assigned = {issue_key(uow.activity_repository, ref) for ref in lane.work_items}
    if not assigned.issuperset(items):
        return False
    if not await lane_finished(uow, lane.id):
        return True
    vetoes = await uow.saved_vetoes()
    return all((lane.id, key) in vetoes for key in items)


async def prepare_urgent(
    uow: UnitOfWork, args: dict[str, Any], *, policy: PickupPolicy
) -> dict[str, Any]:
    """Pin the assignment and clock in the orchestrator's replayable command result."""
    if uow.role != "orchestrator":
        raise LedgerError("forbidden", "only the orchestrator can send urgent work")
    lane = await uow.find_lane(args["lane"])
    if lane is None or lane.state == "archived":
        raise LedgerError("conflict", "urgent work requires a current lane")
    if not args["text"].strip():
        raise LedgerError("invalid", "urgent text must be nonempty")
    refs = (args["item"],) if "item" in args else lane.work_items
    items = tuple(dict.fromkeys(issue_key(uow.activity_repository, ref) for ref in refs))
    if not await _holds(uow, lane, items):
        raise LedgerError("conflict", "the lane no longer holds this work")
    return {
        "message": f"message_{uuid7()}",
        "lane": lane.id,
        "worker": lane.worker,
        "items": list(items),
        "deadline": format_time(uow.now() + policy.window),
    }


async def enqueue_urgent(
    uow: UnitOfWork, cause: Event, *, routes: Mapping[str, DeliveryRoute], board: str | None
) -> Pickup:
    """Queue the existing send once, immediately after appending its command receipt."""
    if (cause.source, cause.kind, cause.fields.get("role")) != (
        "core",
        "core.urgent_send",
        "orchestrator",
    ):
        raise LedgerError("forbidden", "urgent delivery requires an orchestrator receipt")
    target = cause.fields["result"]
    text = json.dumps({**target, "text": cause.fields["args"]["text"]})
    route = routes.get(target["worker"])
    payload = {
        "worker": target["worker"],
        "lane": target["lane"],
        "text": text,
        "message": target["message"],
    }
    key = await uow.enqueue_action(cause, SEND, payload, discriminator=target["message"])
    return Pickup(
        target["message"],
        target["lane"],
        target["worker"],
        tuple(target["items"]),
        datetime.fromisoformat(target["deadline"]),
        key,
        uow.activity_repository,
        route,
        board if route and route.channel == "switchboard" else None,
    )


async def reserve_delivery(
    uow: UnitOfWork,
    pickup: Pickup,
    *,
    policy: PickupPolicy,
    routes: Mapping[str, DeliveryRoute],
    board: str | None,
    shared_workers: Collection[str],
    lease_until: datetime | None,
) -> Pickup | None:
    """Recheck immediately before dispatch or lease. Charge the attempt before external I/O."""
    now = uow.now()
    if pickup.picked_up_at is not None or pickup.attempts > policy.retries:
        return None
    if lease_until is not None and lease_until > now:
        return None
    if pickup.attempts and now < (pickup.retry_at or pickup.deadline):
        return None
    # A worker-wide destination cannot disambiguate sessions, even with an explicit lane.
    route = routes.get(pickup.worker)
    if (
        pickup.worker in shared_workers
        or uow.activity_repository != pickup.repository
        or route is None
        or route != pickup.route
        or (route.channel == "switchboard" and (not board or board != pickup.board))
    ):
        return None
    stop = await uow.active_item(WORKER_STOPPED.name, pickup.lane)
    if stop and stop.context["reason"] == "safety_stop":
        return None
    lanes = await uow.worker_lanes(pickup.worker)
    if (
        len(lanes) != 1
        or lanes[0].id != pickup.lane
        or not await _holds(uow, lanes[0], pickup.items)
    ):
        return None
    retry_at = pickup.deadline if now < pickup.deadline else now + policy.retry_interval
    return replace(pickup, attempts=pickup.attempts + 1, retry_at=retry_at)


async def check_pickup(uow: UnitOfWork, pickup: Pickup, *, now: datetime | None = None) -> Pickup:
    """A tick and a first late receipt share the same inclusive deadline."""
    now = now or uow.now()
    if pickup.miss_item is not None or pickup.picked_up_at is not None or now < pickup.deadline:
        return pickup
    item = await uow.raise_item(
        MISSED_PICKUP.name,
        pickup.message,
        "orchestrator",
        {
            "message": pickup.message,
            "lane": pickup.lane,
            "worker": pickup.worker,
            "items": list(pickup.items),
            "deadline": format_time(pickup.deadline),
            "proposal": "reassign",
        },
    )
    return replace(pickup, miss_item=item.id)


async def accept_pickup(uow: UnitOfWork, pickup: Pickup | None, args: dict[str, Any]) -> Pickup:
    """Apply an authorized receipt to its original assignment, even after a transfer."""
    if (
        pickup is None
        or uow.role != f"worker:{pickup.worker}"
        or args.get("message") != pickup.message
        or args.get("lane") != pickup.lane
    ):
        raise LedgerError("forbidden", "pickup must match the addressed worker, lane and message")
    if pickup.picked_up_at is not None:
        return pickup
    now = uow.now()
    pickup = await check_pickup(uow, pickup, now=now)
    if pickup.miss_item is not None:
        item = await uow.find_item(pickup.miss_item)
        if item is None:
            raise LedgerError("conflict", "missing original pickup occurrence")
        # Preserve the original item ID and any explicit board decision, including closure.
        context = {**item.context, "picked_up_at": format_time(now), "proposal": None}
        await uow.save_item(replace(item, context=context, seq=await uow.allocate_seq()))
    return replace(pickup, picked_up_at=now, retry_at=None)
