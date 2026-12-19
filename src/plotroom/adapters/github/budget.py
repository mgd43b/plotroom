"""What the poller has spent of GitHub's shared per-user limit, and the floor it keeps.

One ``RateBudget`` per project records the core-bucket headers of every response the pollers read
(the two read choke points call ``observe``) and counts the requests. It adds no cooldown of its
own: crossing the floor saves a ``RATE_FLOOR`` row beside the ``PULL_REQUESTS`` and ``DETAILS``
rows, and the existing cooldown reads honor it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Generator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx

from plotroom.core.events import format_time
from plotroom.core.github import RATE_FLOOR, FetchRetry, ReadInterrupted
from plotroom.core.ledger import Ledger
from plotroom.core.merge_controller import MERGE_READY
from plotroom.core.unit_of_work import UnitOfWork
from plotroom.ports.clock import Clock

log = logging.getLogger("plotroom.github")
OPTIONAL_MARGIN = 2  # optional reads stop at this many floors; whole cycles stop at one
CYCLE = "cycle"  # the scheduled poll; anything else is a caller asking for a read
_caller: ContextVar[str] = ContextVar("github_rate_caller", default=CYCLE)
RESERVE_DIVISOR = 4  # a hold's gate-only passes stop at this fraction of the floor


class Admission(Protocol):
    """What forced (webhook-woken) work may still spend; raises to stop it before a request."""

    def admit(self) -> None: ...


_admission: ContextVar[Admission | None] = ContextVar("github_forced_admission", default=None)


@dataclass(frozen=True)
class RateFloor:
    """The requests to leave for other clients: a count, or a share of the limit GitHub reports."""

    count: int | None = None
    share: float = 0.2

    @property
    def enabled(self) -> bool:
        return self.count != 0 and (self.count is not None or self.share > 0)

    def resolve(self, limit: int | None) -> int:
        """The floor in requests; 0 (no floor) when it is a share and no limit has been seen."""
        if self.count is not None:
            return self.count
        return round(self.share * limit) if limit else 0


@dataclass
class Spend:
    requests: int = 0
    not_modified: int = 0
    rest_units: int = 0
    graphql_points: int = 0
    unknown_rest: int = 0
    unknown_graphql: int = 0

    def answer(self, response: httpx.Response, graphql: bool) -> None:
        if response.status_code == 304:
            self.not_modified += 1
        if graphql:
            return  # the cost comes from the bounded JSON document, never the core headers
        if response.status_code == 304:
            self.unknown_rest -= 1  # authenticated conditional GET
        elif 200 <= response.status_code < 400 and "X-RateLimit-Remaining" in response.headers:
            self.rest_units += 1
            self.unknown_rest -= 1

    def graphql_cost(self, document: Any) -> None:
        try:
            cost = document["data"]["rateLimit"]["cost"]
        except TypeError, KeyError, IndexError:
            return
        if type(cost) is int and cost >= 0:
            self.graphql_points += cost
            self.unknown_graphql -= 1


class ScaleDeferred(ReadInterrupted):
    """A scheduled detail pass used its available balance."""


class RateBudget:
    def __init__(self, clock: Clock, floor: RateFloor | None = None) -> None:
        self._clock = clock
        self.floor = floor or RateFloor()
        self.limit: int | None = None
        self.remaining: int | None = None
        self.reset: datetime | None = None
        self._costs: dict[str, Spend] = {}
        self.progress: tuple[int, int] | None = None
        self.scale_mode = False
        self.rest_lock = asyncio.Lock()
        self.cooling_until: datetime | None = None  # the latest cooldown a reader recorded

    def start(self, *, graphql: bool = False) -> Spend:
        """Charge a request before sending it. Even a transport failure costs an attempt."""
        self.admit()
        spend = self._costs.setdefault(_caller.get(), Spend())
        spend.requests += 1
        if graphql:
            spend.unknown_graphql += 1
        else:
            spend.unknown_rest += 1
        return spend

    def observe(
        self, response: httpx.Response, spend: Spend | None = None, *, graphql: bool = False
    ) -> None:
        """Note the core bucket's headers. GraphQL never changes the REST balance."""
        graphql = graphql or response.headers.get("X-RateLimit-Resource") == "graphql"
        (spend or self.start(graphql=graphql)).answer(response, graphql)
        if graphql or response.headers.get("X-RateLimit-Resource", "core") != "core":
            return
        try:
            remaining = int(response.headers["X-RateLimit-Remaining"])
            reset = datetime.fromtimestamp(int(response.headers["X-RateLimit-Reset"]), tz=UTC)
        except KeyError, ValueError, OverflowError, OSError:
            return
        self.remaining, self.reset = remaining, reset
        with suppress(KeyError, ValueError):
            self.limit = int(response.headers["X-RateLimit-Limit"])

    @property
    def requests(self) -> int:
        return sum(cost.requests for cost in self._costs.values())

    @contextmanager
    def calling(self, name: str) -> Generator[None]:
        """Count the requests made inside as ``name``'s, not the scheduled cycle's."""
        token = _caller.set(name)
        try:
            yield
        finally:
            _caller.reset(token)

    @contextmanager
    def admitting(self, admission: Admission) -> Generator[None]:
        """Make every request inside ask ``admission`` first (``admit``)."""
        token = _admission.set(admission)
        try:
            yield
        finally:
            _admission.reset(token)

    def admit(self) -> None:
        """Called before every request: forced work stops here, before it spends anything."""
        admission = _admission.get()
        if admission is not None:
            admission.admit()

    def unguarded_stop(self) -> bool:
        """Recheck on-demand callers after waiting for a concurrent REST request."""
        return (
            self.scale_mode
            and _admission.get() is None
            and (
                self.cooling()
                or not self.can_spend(gate_only=_caller.get() in {"confirm_gate", "ticket_tree"})
            )
        )

    def can_spend(self, *, gate_only: bool) -> bool:
        """Keep the next scale request on the permitted side of the floor or reserve."""
        floor = self.floor.resolve(self.limit)
        if not floor or self.reset is None or self._clock.now() >= self.reset:
            return True
        threshold = floor / RESERVE_DIVISOR if gate_only else floor
        return self.remaining is None or self.remaining > threshold

    def note_cooldown(self, until: datetime) -> None:
        """A reader recorded a cooldown until ``until``: forced work stops while it runs."""
        if self.cooling_until is None or until > self.cooling_until:
            self.cooling_until = until

    def cooling(self) -> bool:
        return self.cooling_until is not None and self._clock.now() < self.cooling_until

    def take_spend(self) -> dict[str, int]:
        spent = {name: cost.requests for name, cost in self._costs.items()}
        self._costs.clear()
        self.progress = None
        return spent

    def report(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "by_caller": {name: asdict(cost) for name, cost in self._costs.items()}
        }
        if self.progress is not None:
            result["completed"], result["deferred"] = self.progress
        return result

    def _below(self, scale: float) -> bool:
        floor = self.floor.resolve(self.limit)
        return (
            floor > 0
            and self.remaining is not None
            and self.reset is not None
            and self._clock.now() < self.reset
            and self.remaining < floor * scale
        )

    def optional_ok(self) -> bool:
        """Whether reads nothing needs right now (deployments, backfills, kept logs) may go on."""
        return not self._below(OPTIONAL_MARGIN)

    def holding(self) -> bool:
        """Whether whole cycles are deferred until the limit resets."""
        return not self.can_spend(gate_only=False) if self.scale_mode else self._below(1)

    def reserve_ok(self) -> bool:  # also what an essential read may still spend
        """Whether a hold may still spend on keeping a merge verdict fresh."""
        if self.scale_mode:
            return self.can_spend(gate_only=True)
        return not self._below(1 / RESERVE_DIVISOR)


@dataclass(frozen=True)
class ScaleAllowance:
    budget: RateBudget
    gate_only: bool

    def admit(self) -> None:
        if self.budget.cooling() or not self.budget.can_spend(gate_only=self.gate_only):
            raise ScaleDeferred


async def hold_until(
    ledger: Ledger, repository: str, now: datetime, budget: RateBudget | None
) -> datetime | None:
    """The saved hold's end, when it still runs and the floor is still configured."""
    if budget is None or not budget.floor.enabled:
        return None  # a floor turned off since the hold was saved frees the poller
    row = await ledger.fetch_retry(repository, RATE_FLOOR)
    until = datetime.fromisoformat(row.until) if row else None
    return until if until is not None and until > now else None


async def enter_hold(ledger: Ledger, clock: Clock, repository: str, budget: RateBudget) -> bool:
    """Save the hold under the floor until the reset. True when it is new (and was logged)."""
    assert budget.reset is not None
    until = budget.reset + timedelta(seconds=1)
    known = await hold_until(ledger, repository, clock.now(), budget)
    if known is not None and known >= until:
        ledger.set_github_hold(format_time(known))
        return False
    # A hold has a known end: no backoff grows from it.
    row = FetchRetry(format_time(until), 60)
    await ledger.run("system", lambda uow: uow.save_fetch_retry(repository, RATE_FLOOR, row))
    ledger.set_github_hold(row.until)
    log.warning(
        "GitHub rate limit down to %s of %s, under the floor of %d: holding polling until %s "
        "(the limit resets then). Board reads serve the last state, with its age; the merge gate "
        "refuses evidence older than its window.",
        budget.remaining,
        budget.limit,
        budget.floor.resolve(budget.limit),
        row.until,
        extra={"project": ledger.project_id},
    )
    return True


async def merge_verdict_live(ledger: Ledger) -> frozenset[str]:
    """The pull requests a merge verdict is open for: the evidence a hold may keep fresh."""

    async def read(uow: UnitOfWork) -> frozenset[str]:
        return frozenset(await uow.active_item_subjects(MERGE_READY))

    return await ledger.run("system", read)
