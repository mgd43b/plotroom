"""Independent, versioned proof for one project's work items."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, Protocol, cast

from plotroom.core.events import FieldSpec, LedgerError, format_time, validate_fields
from plotroom.core.issue_refs import issue_key
from plotroom.core.next_items import ItemKind
from plotroom.core.routing import validate_route_label
from plotroom.core.run_reports import validate_identity
from plotroom.ports.work_items import MAX_WORK_ITEM_BODY_BYTES, WorkItemSource

if TYPE_CHECKING:
    from plotroom.core.lanes import Lane
    from plotroom.core.unit_of_work import UnitOfWork

REQUEST = ItemKind("evidence_request", 20, True, ("Report the requested evidence",))
GAP = ItemKind("evidence_gap", 10, True, ("Investigate the failed check",))
MISSING = ItemKind("evidence_route_missing", 20, True, ("Route the check to an active lane",))
EVIDENCE_ITEMS = (REQUEST, GAP, MISSING)
LOCAL = "local"
_FENCE = "```plotroom-evidence"
_MAX_CHECKS = 64


def _positive(value: int, field: str) -> None:
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise LedgerError("invalid", f"{field} must be a positive SQLite integer")


@dataclass(frozen=True)
class EvidencePolicy:
    project: str
    order: tuple[str, ...]
    sources: Mapping[str, str]
    workers: frozenset[str]
    repository: str | None = None

    def __post_init__(self) -> None:
        if len(self.order) != len(set(self.order)) or LOCAL in self.sources:
            raise ValueError("release order must be unique and local cannot have a source")
        if self.sources and not self.order:
            raise ValueError("release sources require an explicit release order")
        try:
            for label in (*self.order, *self.sources, *self.sources.values()):
                validate_route_label(label, "release configuration")
        except LedgerError as exc:
            raise ValueError(exc.message) from exc

    def qualifies(self, release: str | None, minimum: str | None) -> bool:
        if minimum is None:
            return release is None
        return (
            release in self.order
            and minimum in self.order
            and self.order.index(release) >= self.order.index(minimum)
        )


@dataclass(frozen=True)
class Check:
    kind: str
    environment: str
    route: str
    minimum_release: str | None

    def __post_init__(self) -> None:
        validate_route_label(self.kind, "kind")
        validate_route_label(self.environment, "environment")
        validate_route_label(self.route, "route")
        if self.minimum_release is not None:
            validate_route_label(self.minimum_release, "minimum_release")
        if (self.environment == LOCAL) != (self.minimum_release is None):
            raise LedgerError("invalid", "only local checks require a null minimum_release")


@dataclass(frozen=True)
class Requirements:
    work_item: str
    version: int
    checks: tuple[Check, ...]

    def __post_init__(self) -> None:
        validate_identity(self.work_item, "work_item")
        _positive(self.version, "version")
        if not 1 <= len(self.checks) <= _MAX_CHECKS:
            raise LedgerError("invalid", f"expected 1 to {_MAX_CHECKS} checks")
        if len({(c.kind, c.environment) for c in self.checks}) != len(self.checks):
            raise LedgerError("invalid", "each kind and environment must be unique")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise LedgerError("invalid", "duplicate key in evidence definition")
    return result


def parse_requirements(work_item: str, body: str) -> Requirements | None:
    """Read just the dedicated JSON fence. A partial declaration must never replace a set."""
    try:
        size = len(body.encode())
    except UnicodeError as exc:
        raise LedgerError("invalid", "work-item body must be UTF-8") from exc
    if size > MAX_WORK_ITEM_BODY_BYTES:
        raise LedgerError("invalid", "work-item body exceeds the size limit")
    lines = [line.strip() for line in body.splitlines()]
    starts = [i for i, line in enumerate(lines) if line.startswith(_FENCE)]
    if not starts:
        return None
    if len(starts) != 1 or lines[starts[0]] != _FENCE:
        raise LedgerError("invalid", "expected one plotroom-evidence block")
    start = starts[0] + 1
    try:
        end = lines.index("```", start)
        decoded = json.loads("\n".join(lines[start:end]), object_pairs_hook=_unique)
        if not isinstance(decoded, dict):
            raise ValueError
        data = cast("dict[str, Any]", decoded)
        validate_fields(
            (
                FieldSpec("work_item", "str"),
                FieldSpec("version", "int"),
                FieldSpec("checks", "array"),
            ),
            data,
            "evidence",
        )
        if data["work_item"] != work_item:
            raise LedgerError("invalid", "evidence names a different work item")
        checks = tuple(Check(**check) for check in data["checks"])
        return Requirements(work_item, data["version"], checks)
    except ValueError, TypeError, RecursionError:
        raise LedgerError("invalid", "invalid plotroom-evidence JSON block") from None


async def read_requirements(source: WorkItemSource, work_item: str) -> Requirements | None:
    """Called outside the project writer, after authorizing the source read."""
    validate_identity(work_item, "work_item")
    try:
        body = await source.body(work_item)
    except OSError, ValueError:
        raise LedgerError("unavailable", "the work-item source could not be read") from None
    if body is None:
        raise LedgerError("not_found", "work item not found in the configured source")
    return parse_requirements(work_item, body)


@dataclass(frozen=True)
class Release:
    project: str
    environment: str
    lane: str
    release: str
    succeeded: bool


@dataclass(frozen=True)
class Receipt:
    project: str
    work_item: str
    version: int
    kind: str
    environment: str
    lane: str
    sequence: int
    passed: bool
    reference: str
    release: str | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        _positive(self.version, "version")
        _positive(self.sequence, "sequence")
        validate_identity(self.reference, "reference")
        if type(self.passed) is not bool or (self.reason is None) != self.passed:
            raise LedgerError("invalid", "only a failed receipt requires a reason")
        if self.reason is not None:
            validate_identity(self.reason, "reason")


@dataclass(frozen=True)
class Proof:
    receipt: Receipt
    role: str
    observed_at: str

    def render(self) -> dict[str, Any]:
        return {**asdict(self.receipt), "role": self.role, "observed_at": self.observed_at}


@dataclass(frozen=True)
class CheckKey:
    work_item: str
    version: int
    kind: str
    environment: str

    @property
    def subject(self) -> str:
        return json.dumps(
            [self.work_item, self.version, self.kind, self.environment], separators=(",", ":")
        )


class EvidenceStore(Protocol):
    async def routes_for_lane(self, lane: str) -> tuple[str, ...]: ...
    async def affected_gaps(self, after: str, keys: set[str]) -> tuple[str, ...]: ...
    async def current(self, work_item: str) -> Requirements | None: ...
    async def add(self, definition: Requirements) -> None: ...
    async def tracked(
        self, after: str, environment: str | None, route: str | None
    ) -> tuple[str, ...]: ...
    async def latest(self, key: CheckKey, project: str) -> Proof | None: ...
    async def record(self, proof: Proof) -> None: ...
    async def released(self, environment: str, lane: str, order: tuple[str, ...]) -> str | None: ...
    async def observed(self, environment: str, lane: str, release: str) -> bool: ...
    async def observe(self, fact: Release, role: str, observed_at: str) -> None: ...
    async def requested(self, key: CheckKey) -> str | None: ...
    async def request(self, key: CheckKey, release: str | None) -> None: ...


class Evidence:
    """An input's evidence decisions and board changes share one writer transaction."""

    def __init__(self, uow: UnitOfWork, store: EvidenceStore, policy: EvidencePolicy) -> None:
        self.uow = uow
        self.store = store
        self.policy = policy
        self._holders: dict[str, list[str]] | None = None

    async def _lane(self, lane: str) -> Lane | None:
        current = await self.uow.find_lane(lane)
        if current and current.state != "archived" and current.worker in self.policy.workers:
            return current
        return None

    async def _worker(self, project: str, lane: str) -> None:
        if project != self.policy.project:
            raise LedgerError("forbidden", "evidence belongs to another project")
        current = await self._lane(lane)
        if not current or self.uow.role != f"worker:{current.worker}":
            raise LedgerError("forbidden", "evidence requires the current worker of the lane")

    async def _owner(self, route: str) -> Lane | None:
        lane = await self.uow.find_route(route)
        return await self._lane(lane) if lane else None

    async def _assignments(self) -> dict[str, list[str]]:
        """Match lane_start, including finished lanes that still hold unpushed work."""
        if policy := self.uow.claim_policy:
            from plotroom.core.claim_release import held_assignments

            return await held_assignments(self.uow, policy)
        from plotroom.core.lanes import lane_finished

        holders = await self.uow.work_item_holders()
        candidates = {lane for lanes in holders.values() for lane in lanes}
        finished = {lane for lane in candidates if await lane_finished(self.uow, lane)}
        vetoes: set[tuple[str, str]] = await self.uow.saved_vetoes() if finished else set()
        assignments: dict[str, list[str]] = {}
        for ref, lanes in holders.items():
            key = issue_key(self.policy.repository, ref)
            assigned = assignments.setdefault(key, [])
            for lane in lanes:
                if lane not in assigned and (lane not in finished or (lane, key) in vetoes):
                    assigned.append(lane)
        return assignments

    async def _assignment(self, work_item: str) -> Lane | None:
        if self._holders is None:
            self._holders = await self._assignments()
        assigned = self._holders.get(issue_key(self.policy.repository, work_item), [])
        return await self._lane(assigned[0]) if len(assigned) == 1 else None

    async def track(self, definition: Requirements) -> None:
        if self.uow.role != "orchestrator":
            raise LedgerError("forbidden", "only the orchestrator may track requirements")
        previous = await self.store.current(definition.work_item)
        if previous and definition != previous and definition.version <= previous.version:
            raise LedgerError("conflict", "changed requirements need a newer version")
        if previous != definition:
            if previous:
                for check in previous.checks:
                    key = CheckKey(
                        previous.work_item, previous.version, check.kind, check.environment
                    )
                    await self._clear(key)
            await self.store.add(definition)
        await self._refresh(definition)

    async def _released(self, environment: str) -> str | None:
        source = self.policy.sources.get(environment)
        if not source:
            return None
        return await self.store.released(environment, source, self.policy.order)

    async def _qualifies(self, check: Check, release: str | None) -> bool:
        """A label in the configured order alone is no proof it reached this environment."""
        if not self.policy.qualifies(release, check.minimum_release):
            return False
        if release is None:
            return True
        source = self.policy.sources.get(check.environment)
        return source is not None and await self.store.observed(check.environment, source, release)

    async def observe(self, fact: Release) -> bool:
        await self._worker(fact.project, fact.lane)
        source = self.policy.sources.get(fact.environment)
        if source is None:
            return False
        if source != fact.lane:
            raise LedgerError("forbidden", "wrong release source for this environment")
        if fact.succeeded is not True or fact.release not in self.policy.order:
            return False
        current = await self._released(fact.environment)
        if current and self.policy.qualifies(current, fact.release):
            return False
        await self.store.observe(fact, self.uow.role, format_time(self.uow.now()))
        await self.reconcile(environment=fact.environment)
        return True

    async def record(self, receipt: Receipt) -> None:
        await self._worker(receipt.project, receipt.lane)
        current = await self.store.current(receipt.work_item)
        if not current or current.version != receipt.version:
            raise LedgerError("conflict", "no matching current requirement version")
        key = CheckKey(receipt.work_item, receipt.version, receipt.kind, receipt.environment)
        check = next(
            (c for c in current.checks if (c.kind, c.environment) == (key.kind, key.environment)),
            None,
        )
        if not check:
            raise LedgerError("invalid", "unknown check or environment")
        owner = await self._owner(check.route)
        if not owner or owner.id != receipt.lane:
            raise LedgerError("forbidden", "only the current check owner can report evidence")
        if not await self._qualifies(check, receipt.release):
            raise LedgerError("invalid", "release is unobserved or does not meet the minimum")
        prior = await self.store.latest(key, self.policy.project)
        if prior:
            if prior.receipt == receipt:
                return
            if receipt.sequence <= prior.receipt.sequence:
                raise LedgerError("conflict", "the receipt needs a higher sequence")
            if not self.policy.qualifies(receipt.release, prior.receipt.release):
                raise LedgerError(
                    "conflict", "cannot replace proof with an older release or one of unknown order"
                )
        proof = Proof(receipt, self.uow.role, format_time(self.uow.now()))
        await self.store.record(proof)
        await self._publish(key, check, proof)

    async def status(self, work_item: str) -> dict[str, Any]:
        if self.uow.role != "orchestrator":
            raise LedgerError("forbidden", "only the orchestrator may inspect work-item proof")
        definition = await self.store.current(work_item)
        if not definition:
            return {"work_item": work_item, "state": "untracked"}
        checks: list[dict[str, Any]] = []
        for check in definition.checks:
            owner = await self._owner(check.route)
            key = CheckKey(work_item, definition.version, check.kind, check.environment)
            proof = await self.store.latest(key, self.policy.project)
            state = await self._state(check, proof)
            checks.append(
                {
                    **asdict(check),
                    "owner": owner.id if owner else None,
                    "state": state,
                    "receipt": proof.render() if proof else None,
                }
            )
        states = {row["state"] for row in checks}
        state = "gap" if "gap" in states else "passed" if states == {"passed"} else "needs_evidence"
        return {
            "work_item": work_item,
            "version": definition.version,
            "state": state,
            "checks": checks,
        }

    async def _state(self, check: Check, proof: Proof | None) -> str:
        if proof and not proof.receipt.passed:
            return "gap"
        if (
            proof
            and await self.uow.find_route(check.route) == proof.receipt.lane
            and await self._qualifies(check, proof.receipt.release)
        ):
            return "passed"
        return "needs_evidence"

    async def refresh_recipients(self) -> None:
        """Owner changes affect routes. Assignment changes affect only matching gaps."""
        routes = set(self.uow.changed_routes)
        for lane_id in self.uow.changed_owners:
            routes.update(await self.store.routes_for_lane(lane_id))
        for route in sorted(routes):
            await self.reconcile(route=route)

        refs_changed = set(self.uow.changed_assignments)
        for lane_id in self.uow.assignment_lanes:
            if lane := await self.uow.find_lane(lane_id):
                refs_changed.update(lane.work_items)
        if not refs_changed:
            return
        keys = {issue_key(self.policy.repository, ref) for ref in refs_changed}
        self._holders = None
        after = ""
        while refs := await self.store.affected_gaps(after, keys):
            for ref in refs:
                if definition := await self.store.current(ref):
                    await self._refresh(definition)
            after = refs[-1]

    async def reconcile(self, *, environment: str | None = None, route: str | None = None) -> None:
        """Refresh on startup, a route or lane change, or a successful release. Never poll."""
        self._holders = None
        after = ""
        while refs := await self.store.tracked(after, environment, route):
            for ref in refs:
                definition = await self.store.current(ref)
                if definition:
                    await self._refresh(definition, environment, route)
            after = refs[-1]

    async def _refresh(
        self, definition: Requirements, environment: str | None = None, route: str | None = None
    ) -> None:
        for check in definition.checks:
            if (environment and check.environment != environment) or (
                route and check.route != route
            ):
                continue
            key = CheckKey(definition.work_item, definition.version, check.kind, check.environment)
            await self._publish(key, check, await self.store.latest(key, self.policy.project))

    async def _clear(self, key: CheckKey, *, keep: ItemKind | None = None) -> None:
        for kind in EVIDENCE_ITEMS:
            if kind != keep:
                await self.uow.clear_item(kind.name, key.subject)

    async def _publish(self, key: CheckKey, check: Check, proof: Proof | None) -> None:
        state = await self._state(check, proof)
        if state == "passed":
            await self._clear(key)
            return
        context = {**asdict(key), **asdict(check)}
        if proof and state == "gap":
            recipient = await self._assignment(key.work_item)
            kind = GAP
            context.update(
                assignment=issue_key(self.policy.repository, key.work_item),
                reason=proof.receipt.reason,
                reference=proof.receipt.reference,
                sequence=proof.receipt.sequence,
                release=proof.receipt.release,
            )
        else:
            release = await self._released(check.environment)
            floor = proof.receipt.release if proof else check.minimum_release
            if not self.policy.qualifies(
                release, check.minimum_release
            ) or not self.policy.qualifies(release, floor):
                await self._clear(key)
                return
            recipient = await self._owner(check.route)
            kind = REQUEST if recipient else MISSING
            # Preserve the first eligible release (and any snooze) across later successes.
            # A changed order or source can invalidate that original request on restart.
            first = await self.store.requested(key)
            if (
                first
                and self.policy.qualifies(first, floor)
                and await self._qualifies(check, first)
            ):
                release = first
            else:
                await self.store.request(key, release)
            context["release"] = release
            if proof:
                context["previous_sequence"] = proof.receipt.sequence
        role = f"worker:{recipient.worker}" if recipient else "orchestrator"
        context["lane"] = recipient.id if recipient else None
        if kind == GAP:
            await self.uow.clear_item(REQUEST.name, key.subject)
            if await self._owner(check.route):
                await self.uow.clear_item(MISSING.name, key.subject)
            else:
                await self.uow.raise_item(
                    MISSING.name,
                    key.subject,
                    "orchestrator",
                    {**asdict(key), **asdict(check), "lane": None},
                )
        else:
            await self._clear(key, keep=kind)
        current = await self.uow.active_item(kind.name, key.subject)
        if current and (current.role != role or current.context.get("lane") != context["lane"]):
            await self.uow.clear_item(kind.name, key.subject)
        await self.uow.raise_item(kind.name, key.subject, role, context)


async def sync_requirements(
    uow: UnitOfWork, args: dict[str, Any], *, policy: EvidencePolicy
) -> dict[str, Any]:
    evidence = Evidence(uow, uow.evidence, policy)
    if definition := uow.evidence_definition:
        await evidence.track(definition)
    elif await uow.evidence.current(args["work_item"]):
        raise LedgerError(
            "conflict", "tracked ticket has no evidence block, keeping prior requirements"
        )
    return await evidence.status(args["work_item"])


async def observe_release(
    uow: UnitOfWork, args: dict[str, Any], *, policy: EvidencePolicy
) -> dict[str, Any]:
    evidence = Evidence(uow, uow.evidence, policy)
    return {"advanced": await evidence.observe(Release(**args))}


async def record_receipt(
    uow: UnitOfWork, args: dict[str, Any], *, policy: EvidencePolicy
) -> dict[str, Any]:
    evidence = Evidence(uow, uow.evidence, policy)
    receipt = Receipt(**args)
    await evidence.record(receipt)
    return {
        "work_item": receipt.work_item,
        "version": receipt.version,
        "sequence": receipt.sequence,
    }
