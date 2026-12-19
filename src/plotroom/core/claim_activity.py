"""Project typed worker events and complete branch reads independently of release policy."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from plotroom.core.events import Event, LedgerError
from plotroom.core.issue_refs import issue_key

if TYPE_CHECKING:
    from plotroom.core.lanes import Lane
    from plotroom.core.unit_of_work import UnitOfWork


@dataclass(frozen=True)
class ItemActivity:
    """One assignment. Keep the veto until the worker explicitly clears it."""

    repository: str | None
    lane: str
    worker: str
    item: str
    last_seq: int = 0
    heartbeat_at: datetime | None = None
    message_at: datetime | None = None
    unpushed: bool = False

    @classmethod
    def for_item(cls, repository: str | None, lane: Lane, ref: str) -> ItemActivity:
        key = issue_key(repository, ref)
        if lane.state == "archived" or not any(
            issue_key(repository, item) == key for item in lane.work_items
        ):
            raise LedgerError("conflict", "item is not assigned to this lane")
        return cls(repository, lane.id, lane.worker, key)

    def reported(self, event: Event) -> ItemActivity:
        """Fold ledger events in sequence, after command authorization and intake deduplication.

        Only a status receipt can change the veto. A message may mention an item through
        its typed field, even when the message body describes something else entirely.
        """
        if event.seq <= self.last_seq:
            return self
        fields = event.fields
        match event.source, event.kind:
            case "core", "core.lane_update":
                args = fields["args"]
                if fields["role"] != f"worker:{self.worker}" or args["lane"] != self.lane:
                    return self
                ref = args.get("item")
                unpushed = args.get("unpushed", self.unpushed)
                if type(unpushed) is not bool:
                    return self
            case "claude", "claude.session_message":
                if fields.get("worker") != self.worker or event.lane_id != self.lane:
                    return self
                ref = fields.get("item")
                unpushed = self.unpushed
            case _:
                return self
        if not isinstance(ref, str) or issue_key(self.repository, ref) != self.item:
            return self
        at = datetime.fromisoformat(event.observed_at)
        if event.kind == "claude.session_message":
            return replace(self, last_seq=event.seq, message_at=at)
        return replace(self, last_seq=event.seq, heartbeat_at=at, unpushed=unpushed)


@dataclass(frozen=True)
class BranchObservation:
    """A read started at as_of. An incomplete read has no head or pull set."""

    repository: str
    branch: str
    as_of: datetime
    head_sha: str | None = None
    open_pulls: tuple[int, ...] | None = None


@dataclass(frozen=True)
class BranchActivity:
    """An uninterrupted span of complete observations of the same head without an open PR."""

    latest: BranchObservation | None = None
    quiet_since: datetime | None = None

    def observe(self, read: BranchObservation, *, fresh_for: timedelta) -> BranchActivity:
        previous = self.latest
        if previous is not None:
            if (previous.repository, previous.branch) != (read.repository, read.branch):
                raise ValueError("branch observation belongs to another branch")
            if read.as_of < previous.as_of or read == previous:
                return self
            if read.as_of == previous.as_of:
                # Simultaneous conflicting reads establish no ordering or baseline.
                return BranchActivity(BranchObservation(read.repository, read.branch, read.as_of))
        if not read.head_sha or read.open_pulls != ():
            return BranchActivity(read)
        if (
            previous is not None
            and self.quiet_since is not None
            and previous.open_pulls == ()
            and previous.head_sha == read.head_sha
            and read.as_of - previous.as_of <= fresh_for
        ):
            return BranchActivity(read, self.quiet_since)
        return BranchActivity(read, read.as_of)


async def record_item_activity(uow: UnitOfWork, event: Event, lane_id: str, ref: str) -> None:
    """Project only a newly accepted, authenticated report. Independent of quiet-window ticks."""
    lane = await uow.find_lane(lane_id)
    if not lane or uow.role != f"worker:{lane.worker}":
        raise LedgerError("forbidden", "the reporting worker must own this lane")
    item = ItemActivity.for_item(uow.activity_repository, lane, ref)
    state = await uow.activity.claim_evidence()
    current = state.items.get(lane_id, {}).get(item.item, item)
    updated = current.reported(event)
    if updated.unpushed and uow.claim_policy:
        from plotroom.core.claim_release import held_assignments

        held = await held_assignments(uow, uow.claim_policy)
        if any(other != lane_id for other in held.get(item.item, ())):
            raise LedgerError("conflict", "item is held by another lane")
    await uow.activity.save_item_activity(updated)
    uow.activity_changed = True
