"""Transient wake-up hints from signed webhook deliveries, coalesced and bounded per project.

A delivery never carries a GitHub fact into the projection: it only names what the project's own
poller should read next. Each project has one ``WakeQueue``. The receiver offers it the targets a
delivery names; the poller takes them in batches between its scheduled cycles and runs the reads
under a ``ForcedAllowance``, which every GitHub request of that work passes first.

Everything here is in memory. A restart loses pending hints and the delivery-ID cache, and the
interval poll covers whatever they would have woken.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass

from plotroom.adapters.github.budget import RateBudget
from plotroom.core.github import ReadInterrupted

WINDOW_SECONDS = 1.0  # one fixed window from the first eligible delivery
MAX_PENDING = 64  # targets waiting per project
MAX_DELIVERY_IDS = 4096  # recent delivery IDs kept per project
DELIVERY_ID_SECONDS = 24 * 3600
ROLLING_SECONDS = 60.0
MAX_STARTS = 6  # forced polls per project per rolling minute
MAX_REQUESTS = 30  # GitHub requests of forced work per project per rolling minute
# What only the read of main's CI may use beyond those, so a burst of other hints cannot spend
# it. That read takes about five requests, and one more for each other failed run whose jobs are
# not stored yet; it starts once this many are free. It may also use what the others leave. The
# sums are the hard limits of all forced work in a rolling minute.
MAIN_STARTS = 2
MAIN_REQUESTS = 10
ALL_STARTS = MAX_STARTS + MAIN_STARTS
ALL_REQUESTS = MAX_REQUESTS + MAIN_REQUESTS

# Target kinds: what a forced poll reads.
CLAIM_BRANCH = "claim_branch"
PULL = "pull"  # key: PR number
REVIEWS = "reviews"  # key: PR number
CHECKS = "checks"  # key: head SHA
STATUS = "status"  # key: head SHA
MAIN = "main"  # the default branch's head, every workflow's runs, and the head's checks
MAIN_CI = "main_ci"  # the configured workflow's history there, which judges main
ISSUES = "issues"
DEPLOYMENT = "deployment"  # key: deployment ID
REPOSITORY = "repository"

# What ``offer`` did with a delivery.
QUEUED = "queued"
ABSORBED = "absorbed"
DUPLICATE = "duplicate"
DROPPED = "dropped"
IGNORED = "ignored"


@dataclass(frozen=True, order=True)
class WakeTarget:
    kind: str
    key: str = ""


REPOSITORY_WIDE = WakeTarget(REPOSITORY)
MAIN_CI_HINT = WakeTarget(MAIN_CI)

_reading_main_ci: ContextVar[bool] = ContextVar("github_reading_main_ci", default=False)


@contextmanager
def reading_main_ci() -> Generator[None]:
    """Let the forced requests made inside use the share kept for main's CI."""
    token = _reading_main_ci.set(True)
    try:
        yield
    finally:
        _reading_main_ci.reset(token)


def _free_at(window: deque[float], cap: int, now: float, need: int = 1) -> float:
    """When ``need`` more entries fit under ``cap`` in a trimmed rolling window."""
    over = len(window) + need - cap
    return window[over - 1] + ROLLING_SECONDS if over > 0 else now


@dataclass
class WakeCounters:
    """What the receiver and the pollers it wakes have done since the process started."""

    received: int = 0
    verified: int = 0
    rejected: int = 0
    forced_polls_started: int = 0
    absorbed: int = 0

    def render(self) -> dict[str, int]:
        return asdict(self)


class ForcedReadStopped(ReadInterrupted):
    """Forced work reached a stop before a request: its cap, the rate floor, a cooldown or the
    deadline.

    Outside every read-error tuple, so the resource being read when it is raised records
    nothing, and the forced poll ends at its top.
    """


class WakeQueue:
    """One project's pending targets, recent delivery IDs and rolling forced-work caps."""

    def __init__(
        self,
        counters: WakeCounters | None = None,
        *,
        now: Callable[[], float] = time.monotonic,
        window: float = WINDOW_SECONDS,
        main_ci: bool = True,
    ) -> None:
        self.counters = counters if counters is not None else WakeCounters()
        self.now = now
        self._window = window
        self.claim_branches: set[str] = set()
        self._main_ci = main_ci  # whether the project names the workflow that judges main
        self._seen: OrderedDict[str, float] = OrderedDict()
        self._open: dict[WakeTarget, None] = {}  # the window still collecting
        self._closes_at: float | None = None
        self._ready: dict[WakeTarget, None] = {}  # closed windows no poll has started
        # All forced work in the rolling minute, and the part that is not only main's CI.
        self._starts: deque[float] = deque()
        self._requests: deque[float] = deque()
        self._other_starts: deque[float] = deque()
        self._other_requests: deque[float] = deque()
        self._taken: frozenset[WakeTarget] = frozenset()  # the batch handed out last
        self.changed = asyncio.Event()
        # Deliveries that asked for the repository-wide cycle, counted so a cycle clears only the
        # ones that came before it started; None when none was pending at the cycle's start.
        self._repository_offers = 0
        self._repository_at_cycle: int | None = None
        # The default branch the projection records, refreshed by the poller after each pass, so
        # a push can be classified without a store read.
        self.default_branch: str | None = None

    @property
    def pending(self) -> int:
        return len(self._open) + len(self._ready)

    def offer(self, delivery_id: str, targets: Iterable[WakeTarget]) -> str:
        """Check and record a delivery, and schedule its targets, in one synchronous step."""
        wanted = [t for t in dict.fromkeys(targets) if self._main_ci or t != MAIN_CI_HINT]
        if not wanted:
            return IGNORED
        now = self.now()
        self._forget(now)
        if delivery_id in self._seen:
            return DUPLICATE
        fresh = [t for t in wanted if t not in self._open and t not in self._ready]
        absorbed = len(wanted) - len(fresh)
        if fresh and self.pending + len(fresh) > MAX_PENDING:
            # Not recorded: a redelivery may find room.
            if MAIN_CI_HINT not in fresh:
                return DROPPED
            fresh = [MAIN_CI_HINT]  # one target, so a full queue never hides main's result
        else:
            self._seen[delivery_id] = now
            while len(self._seen) > MAX_DELIVERY_IDS:
                self._seen.popitem(last=False)
        self.counters.absorbed += absorbed
        if REPOSITORY_WIDE in wanted:
            self._repository_offers += 1
        if not fresh:
            return ABSORBED
        if self._closes_at is None:
            self._closes_at = now + self._window
        self._open.update(dict.fromkeys(fresh))
        self.changed.set()
        return QUEUED

    def cycle_started(self) -> None:
        """A scheduled cycle is starting: note whether a repository-wide target is pending."""
        pending = REPOSITORY_WIDE in self._open or REPOSITORY_WIDE in self._ready
        self._repository_at_cycle = self._repository_offers if pending else None

    def cycle_covered(self) -> None:
        """The cycle committed and ran its detail pass: it covers the repository-wide target that
        was pending when it started, unless another delivery asked for it during the cycle, which
        may have read past that change: then the target stays for a woken poll."""
        seen, self._repository_at_cycle = self._repository_at_cycle, None
        if seen is None or seen != self._repository_offers:
            return
        absorbed = False
        for pending in (self._open, self._ready):
            if pending.pop(REPOSITORY_WIDE, False) is None:
                absorbed = True
        if absorbed:
            self.counters.absorbed += 1
        if not self._open:
            self._closes_at = None

    def take(self) -> frozenset[WakeTarget] | None:
        """The ready targets the rolling minute has room for, or None.

        Main's CI needs a start and as many free requests as the share kept for it; the other
        targets need a start and one request of theirs. Either goes without the other, and what
        has no room stays ready.
        """
        now = self.now()
        self._close(now)
        self._trim(now)
        batch = frozenset(
            target
            for target in self._ready
            if (self._main_ci_at(now) if target == MAIN_CI_HINT else self._others_at(now)) <= now
        )
        if not batch:
            return None
        for target in batch:
            del self._ready[target]
        self._taken = batch
        return batch

    def record_start(self) -> None:
        """The batch taken last started its forced poll (after its cooldown check)."""
        now = self.now()
        self._starts.append(now)
        if self._taken != frozenset({MAIN_CI_HINT}):
            self._other_starts.append(now)
        self.counters.forced_polls_started += 1

    def admit_request(self, *, main_ci: bool = False) -> bool:
        """Count one forced request, or say the rolling minute has none left for it."""
        now = self.now()
        self._trim(now)
        if len(self._requests) >= ALL_REQUESTS:
            return False
        if not main_ci:
            if len(self._other_requests) >= MAX_REQUESTS:
                return False
            self._other_requests.append(now)
        self._requests.append(now)
        return True

    def next_time(self) -> float | None:
        """When the queue next needs attention: its window closes, or a capped batch may start."""
        now = self.now()
        times: list[float] = []
        if self._closes_at is not None:
            times.append(self._closes_at)
        if self._ready:
            self._trim(now)
            if MAIN_CI_HINT in self._ready:
                times.append(self._main_ci_at(now))
            if self._ready.keys() - {MAIN_CI_HINT}:
                times.append(self._others_at(now))
        return min(times) if times else None

    def _main_ci_at(self, now: float) -> float:
        """When a batch that reads main's CI may start."""
        return max(
            _free_at(self._starts, ALL_STARTS, now),
            _free_at(self._requests, ALL_REQUESTS, now, MAIN_REQUESTS),
        )

    def _others_at(self, now: float) -> float:
        """When a batch with any other target may start."""
        return max(
            _free_at(self._starts, ALL_STARTS, now),
            _free_at(self._requests, ALL_REQUESTS, now),
            _free_at(self._other_starts, MAX_STARTS, now),
            _free_at(self._other_requests, MAX_REQUESTS, now),
        )

    def _close(self, now: float) -> None:
        if self._closes_at is not None and now >= self._closes_at:
            self._ready.update(self._open)
            self._open.clear()
            self._closes_at = None

    def _trim(self, now: float) -> None:
        for window in (
            self._starts,
            self._requests,
            self._other_starts,
            self._other_requests,
        ):
            while window and window[0] <= now - ROLLING_SECONDS:
                window.popleft()

    def _forget(self, now: float) -> None:
        while self._seen and next(iter(self._seen.values())) <= now - DELIVERY_ID_SECONDS:
            self._seen.popitem(last=False)


class ForcedAllowance:
    """What one forced poll may still spend. ``RateBudget.admit`` asks it before every request."""

    def __init__(self, queue: WakeQueue, budget: RateBudget | None, deadline: float) -> None:
        self._queue = queue
        self._budget = budget
        self._deadline = deadline

    def admit(self) -> None:
        if self._queue.now() >= self._deadline:
            raise ForcedReadStopped("the interval poll is due")
        if self._budget is not None and self._budget.holding():
            raise ForcedReadStopped("the GitHub rate floor is reached")
        if self._budget is not None and self._budget.cooling():
            raise ForcedReadStopped("a GitHub cooldown is running")
        if not self._queue.admit_request(main_ci=_reading_main_ci.get()):
            raise ForcedReadStopped("the forced-request cap is reached")
