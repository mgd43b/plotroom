"""Authority to deliver a failed candidate's hold, checked inside the project writer."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from plotroom.core.actions import Action, finish_action
from plotroom.core.events import LedgerError, format_time
from plotroom.core.merge_lane import owning_lane
from plotroom.core.next_items import ItemKind
from plotroom.core.trigger_actions import SEND, DeliveryRoute

if TYPE_CHECKING:
    from plotroom.core.unit_of_work import UnitOfWork

HOLD_PREFIX = f"{SEND}:train_hold:"
TRAIN_REVIEW = ItemKind(
    "train_failure_review", 10, False, ("Identify the failed PR and route its hold",)
)


@dataclass(frozen=True)
class HoldRouting:
    routes: Mapping[str, DeliveryRoute]
    shared_workers: frozenset[str]
    board: str | None
    drain_enabled: bool

    def matches(
        self, worker: str, route: DeliveryRoute, board: str | None, pins: dict[str, Any]
    ) -> bool:
        if worker in self.shared_workers or self.routes.get(worker) != route:
            return False
        if not route.destination.strip() or route.destination != pins.get("destination"):
            return False
        if any(other != worker and target == route for other, target in self.routes.items()):
            return False
        if route.channel != pins.get("channel"):
            return False
        if route.channel == "claude":
            return self.drain_enabled
        return bool(board) and board == self.board == pins.get("board")


def available_locally(action: Action, uow: UnitOfWork) -> bool:
    lease = action.payload.get("_bridge_lease")
    return action.state == "pending" and (not lease or lease["expires"] <= format_time(uow.now()))


async def allow_hold(
    uow: UnitOfWork,
    action: Action,
    route: DeliveryRoute | None,
    board: str | None,
) -> bool:
    """Validate both the configured route and the actual transport target, or retire the hold."""
    repo, candidate, number = action.key.removeprefix(HOLD_PREFIX).rsplit(":", 2)
    pr = int(number)
    data = action.payload
    lane, worker = data.get("lane"), data.get("worker")
    routing = uow.hold_routing
    if (
        routing
        and route
        and isinstance(worker, str)
        and routing.matches(worker, route, board, data)
        and repo == uow.train_repository == data.get("repository")
        and pr == data.get("pr")
        and candidate == data.get("candidate_sha")
        and lane
    ):
        pull = await uow.pull_request(repo, pr)
        if (
            pull
            and pull.complete
            and pull.state == "open"
            and pull.head_sha == data.get("head_sha")
        ):
            lanes = await uow.active_lanes()
            owner = owning_lane(pull, lanes)
            if (
                owner
                and owner.id == lane
                and owner.worker == worker
                # A shared destination or a competing ready claim leaves no unique recipient.
                and not any(
                    other.id != lane and (other.worker == worker or other.pr == pr)
                    for other in lanes
                )
            ):
                return True

    if not lane:
        # Legacy holds only recorded the lane in the display text. Use it for the
        # review, never as evidence for delivery.
        prefix, suffix = f"Hold PR #{pr} on lane ", f". Train {candidate} failed."
        text = data.get("text", "")
        if text.startswith(prefix) and text.endswith(suffix):
            lane = text[len(prefix) : -len(suffix)]
    await uow.raise_item(
        TRAIN_REVIEW.name,
        f"{repo}:{candidate}:failed",
        "orchestrator",
        {"repository": repo, "candidate_sha": candidate, "pr": pr, "lane": lane},
    )
    if action.state == "pending":
        await finish_action(uow, action, "done")
    return False


async def allow_hold_lease(uow: UnitOfWork, lease: dict[str, Any], now: datetime) -> bool:
    """Recheck a staged message or a still-live receipt before granting delivery."""
    action = await uow.trains.hold_action(lease["action_key"])
    if action is None:
        return False
    if "session_id" in lease:
        route = DeliveryRoute("claude", lease["session_id"])
        if lease["worker"] != action.payload.get("worker"):
            route = None
        if not await allow_hold(uow, action, route, None):
            # Retire using the instant we verified the lease. The clock can cross
            # its expiry during referral, but the writer still owns the same row.
            if "act_id" in lease:
                if await uow.complete_outbox(lease["act_id"], format_time(now)) != action.key:
                    raise LedgerError("conflict", "the train hold lease changed during referral")
            else:
                await uow.pickups.cancel(action.key, now)
            return False
        return True
    board = uow.hold_routing.board if uow.hold_routing else None
    return await allow_hold(uow, action, DeliveryRoute("switchboard", lease["to"]), board)
