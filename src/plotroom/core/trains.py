"""Ordered, result-bound candidates. Every queue operation uses one project transaction."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Literal, Protocol

from plotroom.core.events import Event, FieldSpec, LedgerError, NewEvent
from plotroom.core.github import valid_git_sha
from plotroom.core.github_projection import MAIN
from plotroom.core.merge_gate import (
    GatePolicy,
    GateReason,
    GateSnapshot,
    authorized_label,
    determine_main_verdict,
    evaluate_gate,
    load_gate_snapshot,
    widen_for_cycle,
)
from plotroom.core.merge_lane import owning_lane
from plotroom.core.train_holds import HOLD_PREFIX
from plotroom.core.train_holds import TRAIN_REVIEW as TRAIN_REVIEW
from plotroom.core.trigger_actions import SEND
from plotroom.ports.conflicts import Candidate

if TYPE_CHECKING:
    from plotroom.core.actions import Action
    from plotroom.core.github import PullRequest
    from plotroom.core.outbox import OutboxMessage
    from plotroom.core.trigger_actions import DeliveryRoute
    from plotroom.core.unit_of_work import UnitOfWork


TRAIN_VERIFIED = "core.train_verified"
TRAIN_CHANGED = "core.train_changed"
TRAIN_FIELDS = (
    FieldSpec("repository", "str"),
    FieldSpec("candidate_sha", "str"),
    FieldSpec("base_sha", "str"),
    FieldSpec("members", "array"),
    FieldSpec("state", "str"),
    FieldSpec("result", "object", required=False),
)
type TrainState = Literal["pending", "passed", "failed", "stale", "discarded", "landed"]


def _positive(value: int) -> bool:
    return type(value) is int and 1 <= value <= 2**63 - 1


def authorize_train(role: str) -> None:
    if role not in {"clerk", "orchestrator"}:
        raise LedgerError("forbidden", "only the clerk and orchestrator may operate trains")


@dataclass(frozen=True)
class TrainLimits:
    max_size: int
    max_depth: int

    def __post_init__(self) -> None:
        if not _positive(self.max_size) or not _positive(self.max_depth):
            raise ValueError("train limits must be positive SQLite integers")


@dataclass(frozen=True)
class TrainMember:
    pr: int
    head_sha: str


@dataclass(frozen=True)
class TrainPins:
    base_sha: str
    candidate_sha: str
    members: tuple[TrainMember, ...]
    predecessor: str | None = None

    def validate(self) -> None:
        if (
            not valid_git_sha(self.base_sha)
            or not valid_git_sha(self.candidate_sha)
            or self.base_sha == self.candidate_sha
            or (self.predecessor is not None and self.predecessor != self.base_sha)
            or not self.members
            or any(not _positive(m.pr) or not valid_git_sha(m.head_sha) for m in self.members)
            or len({m.pr for m in self.members}) != len(self.members)
        ):
            raise LedgerError("invalid", "expected exact train SHAs and distinct ordered PR heads")

    def candidate(self) -> Candidate:
        return Candidate(
            self.candidate_sha, self.base_sha, tuple((m.pr, m.head_sha) for m in self.members)
        )


@dataclass(frozen=True)
class TrainResult:
    result_id: str
    passed: bool
    failed_pr: int | None = None

    def validate(self) -> None:
        if (
            not self.result_id.strip()
            or type(self.passed) is not bool
            or (self.failed_pr is not None and (self.passed or not _positive(self.failed_pr)))
        ):
            raise LedgerError("invalid", "expected a result identity and a consistent outcome")


@dataclass(frozen=True)
class Train:
    id: int
    branch: str
    pins: TrainPins
    depth: int
    limits: TrainLimits
    state: TrainState = "pending"
    result: TrainResult | None = None


def conflict_candidates(
    active: tuple[Train, ...], branch: str, tip: str, pulls: Mapping[int, PullRequest]
) -> dict[int, Candidate]:
    """Expose each candidate against the actual tip, including all unlanded ancestors.

    The conflict map reserves peer 0 for the default branch and -1 for its
    standalone candidate. Derive stable, distinct peers from immutable row IDs.
    """
    peers: dict[int, Candidate] = {}
    ancestors: dict[str, Candidate] = {}
    pending = {train.pins.candidate_sha for train in active}
    for train in active:
        pins = train.pins
        if train.branch != branch or any(
            (pull := pulls.get(member.pr)) is None
            or not pull.complete
            or pull.state != "open"
            or pull.head_sha != member.head_sha
            for member in pins.members
        ):
            continue
        candidate = pins.candidate()
        if pins.predecessor is not None and pins.predecessor in pending:
            parent = ancestors.get(pins.predecessor)
            if parent is None:
                continue
            candidate = replace(candidate, tip=tip, members=parent.members + candidate.members)
        elif pins.base_sha != tip:
            continue
        ancestors[candidate.sha] = candidate
        peers[-1 - train.id] = candidate
    return peers


@dataclass(frozen=True)
class TrainVerdict:
    verdict: Literal["MERGE", "REFUSE"]
    pins: TrainPins
    reasons: tuple[GateReason, ...] = ()
    pr: int | None = None


class FixtureTrainQueue(Protocol):
    def land(self, repository: str, expected: TrainPins) -> bool:
        """Atomically compare tip and entire candidate, and advance once on a match."""
        ...


class TrainStore(Protocol):
    async def hold_action(self, key: str) -> Action | None: ...
    async def staged_holds(self, now: str) -> tuple[OutboxMessage, ...]: ...
    async def get(self, repo: str, sha: str) -> Train | None: ...
    async def active(self, repo: str) -> tuple[Train, ...]:
        """In submission order, so each predecessor comes before its descendants."""
        ...

    async def result_owner(self, repo: str, result_id: str) -> str | None: ...
    async def tracked(self, repo: str, pr: int) -> bool: ...
    async def waiting(self, repo: str) -> tuple[int, ...]: ...
    async def add(self, repo: str, train: Train) -> Train: ...
    async def transition(self, train: Train, dispositions: Mapping[int, str]) -> None: ...


class TrainQueue:
    def __init__(
        self,
        uow: UnitOfWork,
        store: TrainStore,
        repo: str,
        limits: TrainLimits,
        routes: Mapping[str, DeliveryRoute],
    ) -> None:
        self.uow = uow
        self.store = store
        self.repo = repo
        self.limits = limits
        self.routes = routes

    async def _tip(self) -> tuple[str, str] | None:
        main = await self.uow.github_resource(self.repo, MAIN, "")
        attrs = main.attributes if main and main.complete else {}
        branch, sha = attrs.get("branch"), attrs.get("head_sha")
        if (
            not isinstance(branch, str)
            or not branch
            or not isinstance(sha, str)
            or not valid_git_sha(sha)
        ):
            return None
        return branch, sha

    async def _audit(self, train: Train, dispositions: Mapping[int, str]) -> Event:
        self.uow.trains_changed = True
        pins = train.pins
        key = f"{self.repo}:{pins.candidate_sha}:{train.state}"
        event = NewEvent(
            "core",
            TRAIN_CHANGED,
            key,
            {
                "repository": self.repo,
                "candidate_sha": pins.candidate_sha,
                "base_sha": pins.base_sha,
                "state": train.state,
                "members": [
                    {**asdict(m), "disposition": dispositions.get(m.pr, "active")}
                    for m in pins.members
                ],
                **({"result": asdict(train.result)} if train.result else {}),
            },
        )
        return (await self.uow.append(event)).event

    async def submit(self, role: str, pins: TrainPins) -> Train:
        from plotroom.core.merge_controller import MERGE_READY

        authorize_train(role)
        if len(pins.members) > self.limits.max_size:
            raise LedgerError("invalid", "train exceeds the configured maximum size")
        pins.validate()
        previous = await self.store.get(self.repo, pins.candidate_sha)
        if previous:
            if previous.pins != pins:
                raise LedgerError("conflict", "this candidate already pins a different train")
            return previous
        tip = await self._tip()
        if not tip:
            raise LedgerError("conflict", "default branch unavailable")
        branch, base = tip
        if pins.candidate_sha == base:
            raise LedgerError("conflict", "a candidate cannot rewind the stack to its root tip")
        active = await self.store.active(self.repo)
        depth = 1
        if pins.predecessor:
            parent = next((t for t in active if t.pins.candidate_sha == pins.predecessor), None)
            if not parent or parent.branch != branch:
                raise LedgerError("conflict", "expected an active predecessor")
            depth = parent.depth + 1
            if depth > self.limits.max_depth:
                raise LedgerError("invalid", "train exceeds the configured maximum stack depth")
        elif base != pins.base_sha:
            raise LedgerError("conflict", "the tested base is not the default tip")
        reserved = {m.pr for t in active for m in t.pins.members}
        for member in pins.members:
            pull = await self.uow.pull_request(self.repo, member.pr)
            if (
                member.pr in reserved
                or not pull
                or not pull.complete
                or pull.state != "open"
                or pull.head_sha != member.head_sha
            ):
                raise LedgerError(
                    "conflict", f"PR #{member.pr} needs an unqueued, open pinned head"
                )
        train = await self.store.add(self.repo, Train(0, branch, pins, depth, self.limits))
        await self._audit(train, {})
        # A first walk or scale refresh may defer the controller. Withdraw any
        # head-only offer in the same transaction that reserves its PR.
        for member in pins.members:
            await self.uow.clear_item(MERGE_READY, str(member.pr))
            self.uow.merge_pull_numbers.add(member.pr)
        return train

    async def record(self, role: str, pins: TrainPins, result: TrainResult) -> Train:
        authorize_train(role)
        pins.validate()
        result.validate()
        train = await self.store.get(self.repo, pins.candidate_sha)
        if train is None or train.pins != pins:
            raise LedgerError("conflict", "result does not match the submitted pins")
        owner = await self.store.result_owner(self.repo, result.result_id)
        if owner is not None:
            if owner != pins.candidate_sha or train.result != result:
                raise LedgerError("conflict", "result identity already used with different inputs")
            return train
        ignored = train.state in {"discarded", "stale"}
        await self.uow.bind_ignored_train_result(
            self.repo, pins.candidate_sha, result.result_id, asdict(result), ignored=ignored
        )
        if ignored:
            return train
        if train.state != "pending":
            raise LedgerError("conflict", "train already has a result")
        train = replace(train, state="passed" if result.passed else "failed", result=result)
        if result.passed:
            await self.store.transition(train, {})
            await self._audit(train, {})
        else:
            await self._remove(train)
            removed = {pins.candidate_sha}
            for child in await self.store.active(self.repo):
                if child.pins.predecessor in removed:
                    await self._remove(replace(child, state="discarded"))
                    removed.add(child.pins.candidate_sha)
        return train

    async def _remove(self, train: Train) -> None:
        """Resolve one candidate once. Uncertain attribution never selects a member."""
        failed = train.state == "failed"
        culprit = train.result.failed_pr if failed and train.result else None
        known = any(m.pr == culprit for m in train.pins.members)
        dispositions: dict[int, str] = {}
        owner = None
        head = None
        for member in train.pins.members:
            pull = await self.uow.pull_request(self.repo, member.pr)
            eligible = pull and pull.complete and pull.state == "open"
            if failed and not known:
                status = "review"
            elif member.pr == culprit:
                status = "held"
                if pull and eligible and pull.head_sha == member.head_sha:
                    owner = owning_lane(pull, await self.uow.active_lanes())
                    head = member.head_sha
            else:
                status = "queued" if eligible else "closed"
            dispositions[member.pr] = status
        await self.store.transition(train, dispositions)
        cause = await self._audit(train, dispositions)
        if failed:
            if owner and (route := self.routes.get(owner.worker)):
                routing = self.uow.hold_routing
                message = (
                    f"Hold PR #{culprit} on lane {owner.id}. "
                    f"Train {train.pins.candidate_sha} failed."
                )
                await self.uow.enqueue_action(
                    cause,
                    SEND,
                    {
                        "worker": owner.worker,
                        "lane": owner.id,
                        "text": message,
                        "channel": route.channel,
                        "destination": route.destination,
                        "board": routing.board
                        if routing and route.channel == "switchboard"
                        else None,
                        "repository": self.repo,
                        "candidate_sha": train.pins.candidate_sha,
                        "pr": culprit,
                        "head_sha": head,
                    },
                    stable_key=f"{HOLD_PREFIX}{self.repo}:{train.pins.candidate_sha}:{culprit}",
                )
            else:
                await self.uow.raise_item(
                    TRAIN_REVIEW.name,
                    cause.upstream_id,
                    "orchestrator",
                    {**cause.fields, "lane": owner.id if owner else None, "pr": culprit},
                )

    async def reconcile(self) -> None:
        """Match projection changes in lineage order, tolerating independent poll arrival."""
        tip = await self._tip()
        invalid: set[str] = set()
        pending: set[str] = set()
        for train in await self.store.active(self.repo):
            pins = train.pins
            if pins.predecessor in invalid:
                await self._remove(replace(train, state="discarded"))
                invalid.add(pins.candidate_sha)
                continue
            waiting = pins.predecessor in pending
            stale = tip is not None and (
                tip[0] != train.branch
                or (not waiting and tip[1] not in {pins.base_sha, pins.candidate_sha})
            )
            landed = (
                not waiting
                and train.state == "passed"
                and tip == (train.branch, pins.candidate_sha)
            )
            for member in pins.members:
                pull = await self.uow.pull_request(self.repo, member.pr)
                if not pull or not pull.complete:
                    landed = False
                    continue
                if pull.head_sha != member.head_sha or pull.state == "closed":
                    stale = True
                if pull.state == "merged" and pull.merge_commit_sha not in (
                    None,
                    pins.candidate_sha,
                ):
                    stale = True
                if pull.state != "merged" or pull.merge_commit_sha != pins.candidate_sha:
                    landed = False
            if stale:
                await self._remove(replace(train, state="stale"))
                invalid.add(pins.candidate_sha)
            elif landed:
                await self._landed(train)
            else:
                pending.add(pins.candidate_sha)

        # A later default tip can arrive before GitHub supplies the merge SHAs.
        # Restore only the observed landing, never the obsolete pass or its children.
        arrivals = {
            pull.merge_commit_sha
            for pull, _ in self.uow.merge_observations.values()
            if pull.repository == self.repo and pull.merge_commit_sha
        }
        for sha in arrivals:
            late = await self.store.get(self.repo, sha)
            if (
                not late
                or late.state != "stale"
                or not await self.uow.find_event("core", TRAIN_VERIFIED, f"{self.repo}:{sha}")
            ):
                continue
            for member in late.pins.members:
                pull = await self.uow.pull_request(self.repo, member.pr)
                if (
                    not pull
                    or not pull.complete
                    or pull.state != "merged"
                    or pull.merge_commit_sha != sha
                    or pull.head_sha != member.head_sha
                ):
                    break
            else:
                await self._landed(late)

    async def _landed(self, train: Train) -> None:
        landed = replace(train, state="landed")
        dispositions = {m.pr: "landed" for m in train.pins.members}
        await self.store.transition(landed, dispositions)
        await self._audit(landed, dispositions)

    async def gate(
        self,
        role: str,
        pins: TrainPins,
        policy: GatePolicy,
        *,
        availability: Callable[[GateSnapshot], GateSnapshot] | None = None,
        fixture: FixtureTrainQueue | None = None,
        confirmed: Mapping[int, GateSnapshot] | None = None,
    ) -> TrainVerdict:
        """Re-evaluate every pin and fixed rule before any simulated effect."""
        authorize_train(role)
        pins.validate()
        train = await self.store.get(self.repo, pins.candidate_sha)
        if not train or train.pins != pins or train.state != "passed":
            return TrainVerdict(
                "REFUSE", pins, (GateReason("train_unverified", "no matching pass"),)
            )
        if pins.predecessor:
            parent = await self.store.get(self.repo, pins.predecessor)
            if not parent or parent.state != "landed":
                return TrainVerdict(
                    "REFUSE", pins, (GateReason("train_waiting", "parent not landed"),)
                )
        if await self._tip() != (train.branch, pins.base_sha):
            return TrainVerdict(
                "REFUSE", pins, (GateReason("main_moved", "tested base is not the current tip"),)
            )
        snapshots = [await load_gate_snapshot(self.uow, self.repo, m.pr) for m in pins.members]
        now = self.uow.now()
        marked_fix = False
        main_verdicts: set[str] = set()
        for member, snapshot in zip(pins.members, snapshots, strict=True):
            verdict = evaluate_gate(
                availability(snapshot) if availability else snapshot,
                policy,
                now,
                expected_head_sha=member.head_sha,
                expected_main_sha=pins.base_sha,
            )
            if verdict.verdict != "MERGE":
                return TrainVerdict("REFUSE", pins, verdict.reasons, member.pr)
            effective = widen_for_cycle(snapshot, policy, now)
            if authorized_label(snapshot, effective, now, policy.fix_label) is not None:
                marked_fix = True
            if confirmed is not None:
                fresh = confirmed.get(member.pr)
                if (
                    fresh is None
                    or fresh.pull is None
                    or snapshot.pull is None
                    or replace(fresh.pull, as_of=snapshot.pull.as_of) != snapshot.pull
                    or fresh.main is None
                    or fresh.main.attributes.get("branch") != train.branch
                ):
                    reason = GateReason("pr_unavailable", "train member confirmation changed")
                    return TrainVerdict("REFUSE", pins, (reason,), member.pr)
                checked = evaluate_gate(
                    fresh,
                    policy,
                    now,
                    expected_head_sha=member.head_sha,
                    expected_main_sha=pins.base_sha,
                )
                if checked.verdict != "MERGE":
                    return TrainVerdict("REFUSE", pins, checked.reasons, member.pr)
                main_verdicts.add(determine_main_verdict(fresh, policy, now).kind)
                if len(main_verdicts) > 1:
                    reason = GateReason("main_changed", "main CI changed between confirmations")
                    return TrainVerdict("REFUSE", pins, (reason,), member.pr)
                if authorized_label(
                    fresh, widen_for_cycle(fresh, policy, now), now, policy.fix_label
                ):
                    marked_fix = True
        if marked_fix and role != "orchestrator":
            reason = GateReason("marked_fix", "only the orchestrator may land a marked fix")
            return TrainVerdict("REFUSE", pins, (reason,))
        if fixture is not None and fixture.land(self.repo, pins) is not True:
            return TrainVerdict(
                "REFUSE", pins, (GateReason("train_moved", "landing pins changed"),)
            )
        return TrainVerdict("MERGE", pins)

    async def verify(self, pins: TrainPins) -> None:
        """Remember the first issued verdict for classification of exact observations."""
        await self.uow.append(
            NewEvent(
                "core",
                TRAIN_VERIFIED,
                f"{self.repo}:{pins.candidate_sha}",
                {
                    "repository": self.repo,
                    "candidate_sha": pins.candidate_sha,
                    "base_sha": pins.base_sha,
                    "members": [asdict(m) for m in pins.members],
                    "state": "verified",
                },
            )
        )
