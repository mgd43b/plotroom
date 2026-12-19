"""Eligibility for proposing a claim release. This decision never changes ownership."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from plotroom.core.claim_activity import BranchActivity, ItemActivity
from plotroom.core.issue_refs import issue_key
from plotroom.core.lanes import Lane, owner_of_branch


@dataclass(frozen=True)
class ClaimLink:
    """An explicit canonical item and branch on one path reservation."""

    item: str
    branch: str
    linked_at: datetime


def quiet_claim_since(
    lane: Lane,
    links: Collection[ClaimLink],
    *,
    repository: str,
    lanes: Collection[Lane],
    items: Mapping[str, ItemActivity],
    branches: Mapping[str, BranchActivity],
    now: datetime,
    window: timedelta | None,
    fresh_for: timedelta,
) -> datetime | None:
    """Return the start of a full quiet window, or None if any linked item holds the path.

    The caller supplies the lane's item records and the project's branch observations
    from the same snapshot. Unmapped paths and missing records always stay held.
    """
    if not links or window is None or window <= timedelta() or fresh_for <= timedelta():
        return None
    assigned = {issue_key(repository, ref) for ref in lane.work_items}
    since: list[datetime] = []
    for link in links:
        work = items.get(link.item)
        remote = branches.get(link.branch)
        if (
            work is None
            or work.unpushed
            or link.item not in assigned
            or (work.repository, work.lane, work.worker, work.item)
            != (repository, lane.id, lane.worker, link.item)
            or owner_of_branch(lanes, link.branch) != lane
            or remote is None
            or remote.quiet_since is None
            or (read := remote.latest) is None
            or (read.repository, read.branch) != (repository, link.branch)
            or not read.head_sha
            or read.open_pulls != ()
            or read.as_of < max(link.linked_at, remote.quiet_since)
            or not timedelta() <= now - read.as_of <= fresh_for
        ):
            return None
        since.extend((link.linked_at, remote.quiet_since))
        since.extend(t for t in (work.message_at, work.heartbeat_at) if t is not None)
    start = max(since)
    return start if now - start >= window else None
