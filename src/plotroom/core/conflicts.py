"""Project-local textual advice. Git work holds neither a read snapshot nor the writer."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, replace
from itertools import chain, combinations
from typing import TYPE_CHECKING, Any

from plotroom.core.github import PullRequest, valid_git_sha
from plotroom.core.github_projection import MAIN
from plotroom.core.merge_lane import owning_lane
from plotroom.ports.conflicts import Candidate, Comparison, ConflictChecker, Landing, Result

if TYPE_CHECKING:
    from plotroom.core.ledger import Ledger
    from plotroom.core.unit_of_work import UnitOfWork
    from plotroom.ports.store import ConflictReader, ConflictStore

WARNING = "textual_conflict"
REMERGE = "remerge_now"
PAGE = 10
BATCH = 32
LANDINGS = 8


@dataclass(frozen=True)
class Inputs:
    pulls: dict[int, PullRequest]
    branch: str
    tip: str
    candidates: dict[int, Candidate]

    @classmethod
    async def read(cls, reader: ConflictReader, repo: str) -> Inputs:
        main = await reader.github_resource(repo, MAIN, "")
        attrs = main.attributes if main and main.complete else {}
        branch, tip = attrs.get("branch"), attrs.get("head_sha")
        if (
            not isinstance(branch, str)
            or not branch
            or not isinstance(tip, str)
            or not valid_git_sha(tip)
        ):
            branch = tip = ""
        pulls = {p.number: p for p in await reader.open_pulls(repo)}
        return cls(pulls, branch, tip, await reader.conflict_candidates(repo))

    def eligible(self, candidate: Candidate) -> bool:
        return (
            candidate.tip == self.tip
            and bool(self.tip)
            and valid_git_sha(candidate.sha)
            and bool(candidate.members)
            and len(dict(candidate.members)) == len(candidate.members)
            and all(
                n in self.pulls and valid_git_sha(sha) and self.pulls[n].head_sha == sha
                for n, sha in candidate.members
            )
        )

    def queue_pin(self, c: Candidate) -> str:
        return json.dumps([self.branch, c.tip, c.sha, c.members])

    def pin(self, pr: int, peer: int) -> Comparison | None:
        pull = self.pulls.get(pr)
        if pull is None:
            return None
        if peer < 0:
            c = self.candidates.get(peer)
            if not c or pr in dict(c.members):
                return None
            return Comparison(pr, peer, pull.head_sha, c.sha, self.queue_pin(c))
        if peer == 0:
            return Comparison(pr, peer, pull.head_sha, self.tip, self.branch)
        other = self.pulls.get(peer)
        if other is None:
            return None
        return Comparison(pr, peer, pull.head_sha, other.head_sha)

    def render(self, pr: int, peer: int) -> dict[str, Any]:
        if peer < 0 and (c := self.candidates.get(peer)):
            members = [n for n, _ in c.members]
            return {"prs": [pr, *members], "candidate": c.sha, "members": members}
        if peer > 0:
            return {"prs": sorted([pr, peer]), "peer": peer, "head": self.pulls[peer].head_sha}
        return {"prs": [pr], "branch": self.branch or None, "tip": self.tip or None}


async def conflict_page(reader: ConflictReader, repo: str, pr: int, offset: int) -> dict[str, Any]:
    view = await Inputs.read(reader, repo)
    rows: list[dict[str, Any]] = []
    if pr in view.pulls:
        cache = await reader.conflict_cache(repo, pr)
        peers = [0, *(n for n in view.pulls if n != pr)]
        peers.extend(peer for peer in view.candidates if view.pin(pr, peer))
        for peer in peers:
            key = (peer, pr) if 0 < peer < pr else (pr, peer)
            rows.append({**view.render(pr, peer), "result": cache.get(key, "unknown")})
        rows.sort(key=lambda row: row["result"] != "conflict")
    return {"comparisons": rows[offset : offset + PAGE], "offset": offset, "total": len(rows)}


async def reconcile(uow: UnitOfWork, repo: str, *, prune: bool = True) -> None:
    """Keep one warning per affected lane and one for the unassigned PRs."""
    tx = uow.conflicts
    view = await Inputs.read(tx, repo)
    if prune:
        valid = {key: c for key, c in view.candidates.items() if view.eligible(c)}
        if valid != view.candidates:
            await tx.set_candidates(repo, valid)
            view = replace(view, candidates=valid)
        queue = json.dumps([view.queue_pin(c) for c in valid.values()])
        await tx.prune_conflicts(repo, view.branch, view.tip, queue)
    lanes = await uow.active_lanes()
    owners = {pr: owning_lane(pull, lanes) for pr, pull in view.pulls.items()}
    if prune:
        for item in await uow.active_items(REMERGE):
            owner = owners.get(item.context["pr"])
            if (
                owner is None
                or owner.id != item.context["lane"]
                or (view.branch and item.context["branch"] != view.branch)
            ):
                await uow.retire_item(REMERGE, item.subject_ref)
            elif item.state == "open" and item.context["tip"] != view.tip:
                # Hide the same occurrence until a fresh ancestry check proves this tip.
                await uow.save_item(replace(item, state="snoozed", seq=await uow.allocate_seq()))
    desired: dict[str, tuple[str, dict[str, Any]]] = {}
    affected: dict[str, set[int]] = {}
    for pr, peers in await tx.conflict_warnings(repo):
        lane = owners[pr]
        key = f"lane:{lane.id}" if lane else "unassigned"
        role = f"worker:{lane.worker}" if lane else "orchestrator"
        if key not in desired:
            desired[key] = (
                role,
                {
                    "lane": lane.id if lane else None,
                    "total": 0,
                    "comparisons": [],
                    "more": "The clerk or orchestrator can page merge_gate(pr, conflict_offset=0).",
                },
            )
            affected[key] = set()
        context = desired[key][1]
        affected[key].add(pr)
        for peer in peers:
            if peer > 0:
                affected[key].add(peer)
                if pr > peer and owners[peer] == lane:
                    continue  # Count a pair once per audience.
            elif peer < 0:
                affected[key].update(n for n, _ in view.candidates[peer].members)
            context["total"] += 1
            if len(context["comparisons"]) < PAGE:
                context["comparisons"].append(
                    {
                        "pr": pr,
                        "head_sha": view.pulls[pr].head_sha,
                        **view.render(pr, peer),
                        "conflicts_for_pr": len(peers),
                    }
                )
    for key, numbers in affected.items():
        desired[key][1]["prs"] = sorted(numbers)
    active = {i.subject_ref: i for i in await uow.active_items(WARNING)}
    for key in active.keys() - desired.keys():
        await uow.clear_item(WARNING, key)
    for key, (role, context) in desired.items():
        if key not in active or active[key].context != context:
            await uow.raise_item(WARNING, key, role, context)


async def set_candidate(
    uow: UnitOfWork, repo: str, candidate: Candidate | None, *, withdraw: bool = False
) -> None:
    if candidate and not (await Inputs.read(uow.conflicts, repo)).eligible(candidate):
        raise ValueError("candidate must pin the current tip and distinct open PR heads")
    await uow.conflicts.set_candidates(
        repo, {-1: candidate} if candidate else {}, withdraw=withdraw
    )
    await reconcile(uow, repo)


async def _deliver(uow: UnitOfWork, repo: str, view: Inputs, confirmed: list[Landing]) -> None:
    lanes = await uow.active_lanes()
    for link in confirmed:
        pull = view.pulls.get(link.waiting)
        if not pull or not (lane := owning_lane(pull, lanes)):
            continue
        subject = f"{repo}:{link.waiting}:{link.sha}"
        if item := await uow.active_item(REMERGE, subject):
            if item.state == "snoozed" and item.context["lane"] == lane.id:
                await uow.save_item(
                    replace(
                        item,
                        state="open",
                        seq=await uow.allocate_seq(),
                        context={**item.context, "tip": view.tip},
                    )
                )
            continue
        if not await uow.conflicts.claim_landing(repo, link):
            continue
        await uow.raise_item(
            REMERGE,
            subject,
            f"worker:{lane.worker}",
            {
                "lane": lane.id,
                "pr": link.waiting,
                "landed_pr": link.blocker,
                "merge_sha": link.sha,
                "branch": view.branch,
                "tip": view.tip,
            },
        )


class ConflictMonitor:
    """One supervised consumer. Resume past unavailable objects so later pairs get a turn."""

    def __init__(self, repo: str, checker: ConflictChecker, store: ConflictStore) -> None:
        self.store = store
        self.repo = repo
        self.checker = checker
        self._cursor = 0
        self._pending_offset = 0
        self._lock = asyncio.Lock()

    def _batch(self, view: Inputs, cache: dict[tuple[int, int], Result]) -> list[Comparison]:
        keys = list(
            chain(
                ((n, 0) for n in view.pulls),
                ((n, peer) for peer in view.candidates for n in view.pulls),
                combinations(view.pulls, 2),
            )
        )
        rows: list[Comparison] = []
        for _ in range(len(keys)):
            key = keys[self._cursor % len(keys)]
            self._cursor = (self._cursor + 1) % len(keys)
            if key in cache:
                continue
            pin = view.pin(*key)
            if pin and valid_git_sha(pin.head) and valid_git_sha(pin.other):
                rows.append(pin)
                if len(rows) == BATCH:
                    break
        return rows

    async def refresh(self, ledger: Ledger) -> bool:
        async with self._lock:
            return await self._refresh(ledger)

    async def _refresh(self, ledger: Ledger) -> bool:
        async with self.store.conflict_reader() as reader:
            view = await Inputs.read(reader, self.repo)
            cache = await reader.conflict_cache(self.repo, None)
            links = await reader.pending_landings(self.repo, self._pending_offset, LANDINGS)
        self._pending_offset = self._pending_offset + LANDINGS if len(links) == LANDINGS else 0
        batch = self._batch(view, cache)
        limit = asyncio.Semaphore(4)

        async def compare(pin: Comparison) -> tuple[Comparison, Result]:
            async with limit:
                return pin, await self.checker.compare(pin.head, pin.other)

        async def landed(sha: str) -> bool:
            async with limit:
                return await self.checker.is_ancestor(sha, view.tip)

        shas = {link.sha for link in links if view.tip and valid_git_sha(link.sha)}
        ancestry = dict(
            zip(shas, await asyncio.gather(*(landed(sha) for sha in shas)), strict=True)
        )
        confirmed = [link for link in links if ancestry.get(link.sha)]
        results = await asyncio.gather(*(compare(pin) for pin in batch))
        completed: list[tuple[Comparison, Result]] = [
            (pin, status) for pin, status in results if status != "unknown"
        ]

        async def publish(uow: UnitOfWork) -> None:
            current = await Inputs.read(uow.conflicts, self.repo)
            exact: list[tuple[Comparison, Result]] = [
                (pin, status) for pin, status in completed if current.pin(pin.pr, pin.peer) == pin
            ]
            await uow.conflicts.save_comparisons(self.repo, exact)
            if any(status == "conflict" for _, status in exact):
                await reconcile(uow, self.repo, prune=False)
            if confirmed and (view.branch, view.tip) == (current.branch, current.tip):
                await _deliver(uow, self.repo, current, confirmed)

        if completed or confirmed:
            await ledger.run("system", publish)
        return bool(completed) and len(batch) == BATCH
