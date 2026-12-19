"""Keep assignment holds and path reservations together through explicit confirmation."""

import json
from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from plotroom.core.claim_activity import BranchActivity, BranchObservation, ItemActivity
from plotroom.core.events import LedgerError, format_time
from plotroom.core.issue_refs import issue_key
from plotroom.core.next_items import ItemKind
from plotroom.core.quiet_window import ClaimLink, quiet_claim_since

if TYPE_CHECKING:
    from plotroom.core.lanes import Lane
    from plotroom.core.unit_of_work import UnitOfWork

RELEASE_PROPOSAL = ItemKind(
    "claim_release_proposal",
    30,
    True,
    ("Review and confirm the quiet claim release",),
    acknowledgeable=False,
)


@dataclass(frozen=True)
class ClaimPolicy:
    repository: str
    window: timedelta
    fresh_for: timedelta


@dataclass(frozen=True)
class ClaimEvidence:
    """The current writer transaction's explicit bindings and observations."""

    links: dict[str, dict[str, tuple[ClaimLink, ...]]]
    items: dict[str, dict[str, ItemActivity]]
    branches: dict[str, BranchActivity]

    def _vetoes(self, lane: str) -> set[str]:
        return {key for key, work in self.items.get(lane, {}).items() if work.unpushed}

    def guard_release(self, lane: str, globs: Collection[str] | None) -> None:
        """An archive releases everything. A legacy path could cover any vetoed item."""
        vetoes = self._vetoes(lane)
        mapped = self.links.get(lane, {})
        if vetoes and (
            globs is None
            or any(
                not mapped.get(path) or any(link.item in vetoes for link in mapped[path])
                for path in globs
            )
        ):
            raise LedgerError("conflict", "the worker must clear its unpushed work first")

    def held(
        self, lane: Lane, repository: str, globs: Collection[str], *, finished: bool
    ) -> set[str]:
        """Use the same keys for suggestions and for refusing a second owner."""
        assigned = {issue_key(repository, ref) for ref in lane.work_items}
        if not finished:
            return assigned
        held = self._vetoes(lane.id)
        for path in globs:
            links = self.links.get(lane.id, {}).get(path)
            if not links or any(link.item not in assigned for link in links):
                return assigned
            held.update(link.item for link in links)
        return held


def _groups(
    globs: Collection[str], mapped: Mapping[str, tuple[ClaimLink, ...]]
) -> Iterator[tuple[list[str], list[ClaimLink]]]:
    """An item and all its paths must move together, including transitive shared paths."""
    by_item: dict[str, set[str]] = defaultdict(set)
    for path in globs:
        if not mapped.get(path):
            return  # an unmapped reservation could belong to any assignment
        for link in mapped[path]:
            by_item[link.item].add(path)
    remaining = set(globs)
    for path in sorted(globs):
        if path not in remaining:
            continue
        remaining.remove(path)
        stack = [path]
        paths: list[str] = []
        links: list[ClaimLink] = []
        while stack:
            current = stack.pop()
            paths.append(current)
            links.extend(mapped[current])
            for link in mapped[current]:
                more = by_item.pop(link.item, set()) & remaining
                remaining.difference_update(more)
                stack.extend(more)
        yield sorted(paths), links


async def _eligible(
    uow: UnitOfWork, policy: ClaimPolicy, state: ClaimEvidence, lane_id: str | None = None
) -> dict[str, dict[str, Any]]:
    lanes = await uow.active_lanes()
    paths: dict[str, list[str]] = defaultdict(list)
    for claim in await uow.lane_claims(lane_id):
        paths[claim.lane].append(claim.glob)
    projected = {
        pr.branch
        for pr in await uow.open_pulls(policy.repository)
        if not pr.head_repository or pr.head_repository.casefold() == policy.repository.casefold()
    }
    candidates: dict[str, dict[str, Any]] = {}
    for lane in lanes:
        if lane.id not in paths:
            continue
        for globs, links in _groups(paths[lane.id], state.links.get(lane.id, {})):
            branches = sorted({link.branch for link in links})
            if projected.intersection(branches):
                continue
            since = quiet_claim_since(
                lane,
                links,
                repository=policy.repository,
                lanes=lanes,
                items=state.items.get(lane.id, {}),
                branches=state.branches,
                now=uow.now(),
                window=policy.window,
                fresh_for=policy.fresh_for,
            )
            if since is None:
                continue
            items = sorted({link.item for link in links})
            subject = json.dumps([lane.id, items])
            candidates[subject] = {
                "repository": policy.repository,
                "lane": lane.id,
                "worker": lane.worker,
                "work_items": items,
                "globs": globs,
                "branches": branches,
                "quiet_since": format_time(since),
                "window_seconds": int(policy.window.total_seconds()),
            }
    return candidates


async def reconcile_proposals(
    uow: UnitOfWork, policy: ClaimPolicy, state: ClaimEvidence, *, tick: bool = True
) -> None:
    """Only a tick opens proposals. Never reuse consent after the evidence changes."""
    desired = await _eligible(uow, policy, state)
    kind = RELEASE_PROPOSAL.name
    for current in await uow.active_items(kind):
        if desired.get(current.subject_ref) != current.context:
            await uow.clear_item(kind, current.subject_ref)
    if not tick:
        return
    for subject, context in desired.items():
        await uow.raise_item(kind, subject, f"worker:{context['worker']}", context)


def _at(value: datetime | None) -> str | None:
    return format_time(value) if value is not None else None


async def confirm_release(
    uow: UnitOfWork,
    policy: ClaimPolicy,
    state: ClaimEvidence,
    lane_id: str,
    proposal: str,
    reads: Mapping[str, BranchObservation],
) -> dict[str, Any]:
    """Recheck the exact occurrence in the writer after committing the live branch reads.

    The handler returns this evidence in its ordinary, replay-safe command receipt.
    """
    from plotroom.core.lanes import save_lane_items

    lane = await uow.find_lane(lane_id)
    if lane is None or uow.role not in ("orchestrator", f"worker:{lane.worker}"):
        raise LedgerError("forbidden", "confirmation requires the lane owner or orchestrator")
    item = await uow.find_item(proposal)
    if (
        item is None
        or item.kind != RELEASE_PROPOSAL.name
        or item.state != "open"
        or item.context["lane"] != lane_id
        or (await _eligible(uow, policy, state, lane_id)).get(item.subject_ref) != item.context
    ):
        raise LedgerError("conflict", "release proposal is no longer current")
    context = item.context
    branch_evidence: dict[str, Any] = {}
    for branch in context["branches"]:
        read = reads.get(branch)
        if (
            read is None
            or read.open_pulls is None
            or read.open_pulls
            or read != state.branches[branch].latest
        ):
            raise LedgerError("conflict", "release proposal needs a fresh branch check")
        branch_evidence[branch] = {
            "as_of": format_time(read.as_of),
            "head_sha": read.head_sha,
            "open_pulls": list(read.open_pulls),
        }
    worker_evidence: dict[str, Any] = {}
    for key in context["work_items"]:
        work = state.items[lane_id][key]
        worker_evidence[key] = {
            "heartbeat_at": _at(work.heartbeat_at),
            "message_at": _at(work.message_at),
            "unpushed": work.unpushed,
        }
    remaining = tuple(
        ref for ref in lane.work_items if issue_key(policy.repository, ref) not in worker_evidence
    )
    await uow.delete_claims(lane_id, context["globs"])
    await save_lane_items(uow, lane, remaining)
    await uow.clear_item(item.kind, item.subject_ref)
    return {
        **context,
        "proposal": proposal,
        "actor": uow.role,
        "released_at": format_time(uow.now()),
        "worker_evidence": worker_evidence,
        "branch_evidence": branch_evidence,
    }


class CheckBranches(Exception):
    """An authorized confirmation needs a live read outside the writer."""

    def __init__(self, branches: list[str]) -> None:
        super().__init__("check current branch evidence")
        self.branches = branches


async def confirm_proposal(
    uow: UnitOfWork, lane: str, proposal: str, patterns: set[str]
) -> dict[str, Any]:
    policy = uow.claim_policy
    item = await uow.find_item(proposal)
    if (
        policy is None
        or item is None
        or item.kind != RELEASE_PROPOSAL.name
        or item.state != "open"
        or item.context["lane"] != lane
        or set(item.context["globs"]) != patterns
    ):
        raise LedgerError("conflict", "release proposal must match the lane and all paths")
    if uow.claim_reads is None:
        raise CheckBranches(item.context["branches"])
    evidence = await uow.activity.claim_evidence(policy.repository)
    audit = await confirm_release(uow, policy, evidence, lane, proposal, uow.claim_reads)
    return {"changed": True, **audit}


async def held_assignments(uow: UnitOfWork, policy: ClaimPolicy) -> dict[str, list[str]]:
    """One eligibility decision for both next and lane_start inside their transactions."""
    evidence = await uow.activity.claim_evidence()
    paths: dict[str, list[str]] = defaultdict(list)
    for claim in await uow.lane_claims():
        paths[claim.lane].append(claim.glob)
    holders: dict[str, list[str]] = defaultdict(list)
    for lane in await uow.active_lanes():
        if not lane.work_items:
            continue
        checklist = await uow.find_checklist(lane.id)
        for key in evidence.held(
            lane,
            policy.repository,
            paths[lane.id],
            finished=checklist is not None and checklist.finished,
        ):
            holders[key].append(lane.id)
    return holders


async def bind_claim(
    uow: UnitOfWork, lane_id: str, paths: list[str], ref: str, branch: str | None
) -> bool:
    from plotroom.core.lanes import owner_of_branch

    policy = uow.claim_policy
    if not policy:
        raise LedgerError("invalid", "item mappings require claim_quiet_seconds")
    lane = await uow.find_lane(lane_id)
    assert lane is not None
    name = lane.branch if branch is None else branch
    if (
        not name.strip()
        or any(part in ("", ".", "..") for part in name.split("/"))
        or owner_of_branch(await uow.active_lanes(), name) != lane
    ):
        raise LedgerError("conflict", "claim branch must belong to exactly this lane")
    item = ItemActivity.for_item(policy.repository, lane, ref)
    if any(other != lane.id for other in (await held_assignments(uow, policy)).get(item.item, ())):
        raise LedgerError("conflict", "item is held by another lane")
    state = await uow.activity.claim_evidence()
    mapping = state.links.get(lane.id, {})
    new = [
        path
        for path in paths
        if not any(link.item == item.item and link.branch == name for link in mapping.get(path, ()))
    ]
    if not new:
        return False
    if item.item not in state.items.get(lane.id, {}):
        await uow.activity.save_item_activity(item)
    await uow.activity.link_claims(lane.id, new, ClaimLink(item.item, name, uow.now()))
    uow.activity_changed = True
    return True
