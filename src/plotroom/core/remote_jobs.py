"""Detached jobs inside one authenticated project's writer transaction.

The worker owns both the host and a durable action-key journal. Only a first dispatch
response authorizes work, after commit. A worker that missed a response must reconcile
by job ID. Neither a status read nor a command receipt is dispatch authority.
"""

import re
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol
from uuid import uuid7

from plotroom.core.events import LedgerError, format_time

if TYPE_CHECKING:
    from plotroom.core.lanes import Lane
    from plotroom.core.unit_of_work import UnitOfWork

_FRESH = timedelta(seconds=30)
_ALIAS = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_KEY = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}")
_STATES = frozenset(
    {
        "running",
        "unknown",
        "unreachable",
        "missing",
        "incomplete",
        "complete",
        "not_started",
        "lost",
    }
)


@dataclass(frozen=True)
class JobTarget:
    """Configured names and a lexical remote directory. Never resolve it on this host."""

    host: str
    name: str
    root: str

    def __post_init__(self) -> None:
        if not _ALIAS.fullmatch(self.host) or not _ALIAS.fullmatch(self.name):
            raise ValueError("expected a host alias and job name")
        if len(self.root) > 1024 or not re.fullmatch(
            r"(/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*)+", self.root
        ):
            raise ValueError("expected a canonical absolute remote root")


@dataclass(frozen=True)
class JobIdentity:
    job_id: str
    host: str
    log_path: str
    result_path: str


@dataclass(frozen=True)
class JobResult:
    exit_status: int
    body: str

    def __post_init__(self) -> None:
        if type(self.exit_status) is not int or not -(2**31) <= self.exit_status < 2**31:
            raise LedgerError("invalid", "expected an integer exit status")
        try:
            size = len(self.body.encode("utf-8"))
        except UnicodeError:
            raise LedgerError("invalid", "expected a UTF-8 result") from None
        if size > 65536:
            raise LedgerError("invalid", "result exceeds 64 KiB")


@dataclass(frozen=True)
class Observation:
    identity: JobIdentity
    at: datetime
    state: str
    # Worker-generated process incarnation including the boot and creation identity, never a PID.
    instance: str | None = None
    result: JobResult | None = None


@dataclass(frozen=True)
class Dispatch:
    key: str
    kind: Literal["start", "cancel"]
    identity: JobIdentity
    name: str
    instance: str | None = None
    expires_at: datetime | None = None


@dataclass(frozen=True)
class RemoteJob:
    project: str
    request: str
    lane: str
    worker: str
    target: JobTarget
    job_id: str
    dispatched_at: datetime | None = None
    instance: str | None = None
    observation: str = "requested"
    observed_at: datetime | None = None
    receipt: JobResult | None = None
    collected_at: datetime | None = None
    attempts: int = 0
    retry_at: datetime | None = None

    @property
    def identity(self) -> JobIdentity:
        base = f"{self.target.root}/{self.job_id}"
        return JobIdentity(self.job_id, self.target.host, f"{base}/job.log", f"{base}/result.json")

    @property
    def result(self) -> JobResult | None:
        return self.receipt if self.collected_at is not None else None

    def render(self) -> dict[str, Any]:
        """Show only the collected result, even between intake and the next tick."""
        return {
            **asdict(self.identity),
            "request": self.request,
            "lane": self.lane,
            "worker": self.worker,
            "name": self.target.name,
            "instance": self.instance,
            "observation": self.observation,
            "observed_at": format_time(self.observed_at) if self.observed_at else None,
            "retry_at": format_time(self.retry_at) if self.retry_at else None,
            "collected_at": format_time(self.collected_at) if self.collected_at else None,
            "result": asdict(self.result) if self.result else None,
        }

    def live(self, now: datetime) -> bool:
        return (
            self.observation == "running"
            and self.instance is not None
            and self.observed_at is not None
            and timedelta() <= now - self.observed_at < _FRESH
        )


@dataclass(frozen=True)
class Cancellation:
    project: str
    request: str
    cancel_id: str
    state: str
    requested_at: datetime
    expires_at: datetime | None


class RemoteJobStore(Protocol):
    async def find(self, project: str, request: str) -> RemoteJob | None: ...
    async def unresolved(self, project: str, lane: str, host: str, name: str) -> bool: ...
    async def outstanding(self, project: str, lane: str) -> bool: ...
    async def save(self, job: RemoteJob) -> None: ...
    async def due(
        self, project: str, now: datetime, targets: frozenset[JobTarget]
    ) -> list[RemoteJob]: ...
    async def pending(
        self, project: str, lane: str, worker: str, targets: frozenset[JobTarget], after: str
    ) -> list[RemoteJob]: ...
    async def cancellation(self, project: str, cancel_id: str) -> Cancellation | None: ...
    async def active(self, project: str, request: str) -> Cancellation | None: ...
    async def save_cancel(self, cancel: Cancellation) -> None: ...


class JobContext(Protocol):
    @property
    def role(self) -> str: ...
    def now(self) -> datetime: ...
    async def find_lane(self, lane_id: str) -> Lane | None: ...


def validate_job_key(value: str) -> None:
    if not _KEY.fullmatch(value):
        raise LedgerError("invalid", "expected a simple remote job key")


@dataclass(frozen=True)
class RemoteJobs:
    """The project and allowed targets come from the authenticated ledger, never a report."""

    uow: JobContext
    store: RemoteJobStore
    project: str
    targets: frozenset[JobTarget] = frozenset()

    def __post_init__(self) -> None:
        if not re.fullmatch("[a-z0-9_-]+", self.project):
            raise ValueError("expected a project slug")
        if len({(t.host, t.name) for t in self.targets}) != len(self.targets):
            raise ValueError("ambiguous remote job target")

    def _require(self, role: str) -> None:
        if self.uow.role != role:
            raise LedgerError("forbidden", "unauthorized remote job operation")

    async def _worker(self, lane: str) -> str:
        current = await self.uow.find_lane(lane)
        if current is None or current.state == "archived":
            raise LedgerError("forbidden", "remote job requires a current lane")
        return current.worker

    async def inspect(self, lane: str, request: str) -> RemoteJob:
        """The orchestrator can still recover results after archiving the original lane."""
        self._require("orchestrator")
        job = await self.store.find(self.project, request)
        if not job or job.lane != lane or job.target not in self.targets:
            raise LedgerError("forbidden", "remote job is outside this binding")
        return job

    async def status(self, lane: str, request: str) -> RemoteJob:
        worker = await self._worker(lane)
        if self.uow.role != "orchestrator":
            self._require(f"worker:{worker}")
        job = await self.store.find(self.project, request)
        if not job or job.lane != lane or job.worker != worker or job.target not in self.targets:
            raise LedgerError("forbidden", "remote job is outside this binding")
        return job

    async def _worker_job(self, lane: str, request: str) -> RemoteJob:
        job = await self.status(lane, request)
        self._require(f"worker:{job.worker}")
        return job

    async def inbox(self, lane: str, after: str = "") -> list[dict[str, str | None]]:
        """Read outstanding requests. No message here is permission to start or stop."""
        worker = await self._worker(lane)
        self._require(f"worker:{worker}")
        if after:
            validate_job_key(after)
        items: list[dict[str, str | None]] = []
        for job in await self.store.pending(self.project, lane, worker, self.targets, after):
            cancel = await self.store.active(self.project, job.request)
            now = self.uow.now()
            check = (
                cancel
                if cancel
                and cancel.state == "pending"
                and cancel.expires_at
                and now < cancel.expires_at
                and job.live(now)
                else None
            )
            items.append(
                {
                    "request": job.request,
                    "name": job.target.name,
                    **asdict(job.identity),
                    "observation": job.observation,
                    "cancel_id": check.cancel_id if check else None,
                    "check_after": format_time(check.requested_at) if check else None,
                    "reconcile_cancel": (
                        cancel.cancel_id if cancel and cancel.state == "dispatched" else None
                    ),
                }
            )
        return items

    async def request(self, lane: str, request: str, host: str, name: str) -> RemoteJob:
        self._require("orchestrator")
        validate_job_key(request)
        worker = await self._worker(lane)
        targets = [t for t in self.targets if t.host == host and t.name == name]
        if len(targets) != 1:
            raise LedgerError("forbidden", "expected one allowed remote target")
        target = targets[0]
        previous = await self.store.find(self.project, request)
        if previous:
            if (previous.lane, previous.worker, previous.target) != (lane, worker, target):
                raise LedgerError("conflict", "request already bound to another job")
            return previous
        if await self.store.unresolved(self.project, lane, host, name):
            raise LedgerError("conflict", "reconcile the previous launch first")
        job = RemoteJob(self.project, request, lane, worker, target, f"{self.project}-{uuid7()}")
        await self.store.save(job)
        return job

    async def start(self, lane: str, request: str, job_id: str) -> Dispatch | None:
        job = await self._worker_job(lane, request)
        if job_id != job.job_id:
            raise LedgerError("conflict", "unrecognized remote job identity")
        if job.dispatched_at is not None:
            return None
        now = self.uow.now()
        await self.store.save(
            replace(job, dispatched_at=now, observation="uncertain", retry_at=now)
        )
        return Dispatch(f"start:{job.job_id}", "start", job.identity, job.target.name)

    async def report(self, lane: str, request: str, report: Observation) -> None:
        job = await self._worker_job(lane, request)
        if report.identity != job.identity or job.dispatched_at is None:
            raise LedgerError("conflict", "unrecognized remote job identity")
        if report.at.utcoffset() is None or not job.dispatched_at <= report.at <= self.uow.now():
            raise LedgerError("invalid", "invalid observation time")
        if report.state not in _STATES or (report.state == "complete") != (
            report.result is not None
        ):
            raise LedgerError("invalid", "expected an observation or a complete result")
        if report.instance is not None:
            validate_job_key(report.instance)
            if report.instance.isdecimal():
                raise LedgerError("invalid", "a process ID is not an instance")
        if report.state in {"running", "complete"} and not report.instance:
            raise LedgerError("invalid", "expected a process instance")
        if report.state == "lost" and (not job.instance or report.instance != job.instance):
            raise LedgerError("conflict", "loss requires the known instance")
        if job.observation == "not_started" and report.state != "not_started":
            raise LedgerError("conflict", "the worker retired this start")
        if report.state == "not_started":
            # The worker has permanently spent the start key without executing it.
            # Missing files or a silent host can never imply this observation.
            if job.instance or report.instance or (job.observed_at and report.at < job.observed_at):
                raise LedgerError("conflict", "cannot retire a known or newer launch")
            await self.store.save(
                replace(job, observation=report.state, observed_at=report.at, retry_at=None)
            )
            return
        mismatch = job.instance is not None and report.instance not in (None, job.instance)
        if job.observation in {"canceled", "lost"} and (report.result is None or mismatch):
            return
        if job.receipt is not None:
            if report.result is not None and (mismatch or job.receipt != report.result):
                raise LedgerError("conflict", "completed result is immutable")
            return
        if mismatch:
            report = Observation(job.identity, report.at, "mismatch")
        older = job.observed_at is not None and report.at < job.observed_at
        if report.state != "running":
            cancel = await self.store.active(self.project, request)
            # Even if recovery arrived first, an intervening outage spends this check.
            if (
                cancel
                and cancel.state == "pending"
                and (not older or report.at >= cancel.requested_at or report.result)
            ):
                await self.store.save_cancel(replace(cancel, state="refused"))
        # At equal times prefer the negative observation. A matching final receipt
        # can arrive out of order and still ends cancellation authority.
        if not report.result and (
            older or (report.at == job.observed_at and report.state == "running")
        ):
            # Learn identity even when a newer observation rules out liveness.
            if job.instance is None and report.state == "running":
                await self.store.save(replace(job, instance=report.instance))
            return
        retry_at = None if report.state == "lost" else job.retry_at
        await self.store.save(
            replace(
                job,
                instance=job.instance
                or (report.instance if report.state in {"running", "complete"} else None),
                observed_at=report.at,
                observation=report.state,
                receipt=report.result,
                retry_at=self.uow.now() if report.result else retry_at,
            )
        )

    async def poll(self) -> int:
        """Collect committed receipts. No tick reads a host or grants authority."""
        self._require("system")
        if not self.targets:
            return 0
        now = self.uow.now()
        count = 0
        for job in await self.store.due(self.project, now, self.targets):
            if job.receipt is not None:
                await self.store.save(replace(job, collected_at=now, retry_at=None))
                count += 1
            else:
                delay = timedelta(seconds=min(60, 2 ** min(job.attempts, 6)))
                await self.store.save(replace(job, attempts=job.attempts + 1, retry_at=now + delay))
        return count

    async def cancel(self, lane: str, request: str, job_id: str, cancel_id: str) -> str:
        self._require("orchestrator")
        validate_job_key(cancel_id)
        job = await self.status(lane, request)
        previous = await self.store.cancellation(self.project, cancel_id)
        now = self.uow.now()
        if previous:
            if previous.request != request:
                raise LedgerError("conflict", "cancel key already used for another request")
            if job_id != job.job_id:
                return "refused"
            if previous.state == "pending" and previous.expires_at and previous.expires_at <= now:
                await self.store.save_cancel(replace(previous, state="refused"))
                return "refused"
            return previous.state
        active = await self.store.active(self.project, request)
        if active and active.state == "pending" and active.expires_at and active.expires_at <= now:
            await self.store.save_cancel(replace(active, state="refused"))
            active = None
        # Even a refusal spends the key. A retry cannot turn a refusal into a dispatch.
        state, expires = "refused", None
        if not active and job.job_id == job_id and job.live(now) and job.observed_at:
            state, expires = "pending", job.observed_at + _FRESH
        cancel = Cancellation(self.project, request, cancel_id, state, now, expires)
        await self.store.save_cancel(cancel)
        return state

    async def dispatch_cancel(
        self, lane: str, request: str, cancel_id: str, check: Observation
    ) -> Dispatch | None:
        job = await self._worker_job(lane, request)
        if check.identity != job.identity:
            raise LedgerError("conflict", "unrecognized remote job identity")
        cancel = await self.store.cancellation(self.project, cancel_id)
        if not cancel or cancel.request != request or cancel.state != "pending":
            return None
        now = self.uow.now()
        if (
            not job.live(now)
            or cancel.expires_at is None
            or now >= cancel.expires_at
            or check.instance != job.instance
            or check.state != "running"
            or check.result is not None
            or check.at.utcoffset() is None
            or not cancel.requested_at < check.at <= now
            or (job.observed_at is not None and check.at < job.observed_at)
        ):
            await self.store.save_cancel(replace(cancel, state="refused"))
            # The last successful report may still be inside its freshness window.
            # A failed recheck requires fresh identification even for a new request.
            if job.receipt is None:
                await self.store.save(replace(job, observation="unknown", observed_at=now))
            return None
        await self.store.save_cancel(replace(cancel, state="dispatched"))
        return Dispatch(
            f"cancel:{job.job_id}:{cancel_id}",
            "cancel",
            job.identity,
            job.target.name,
            job.instance,
            cancel.expires_at,
        )

    async def outcome(
        self, lane: str, request: str, cancel_id: str, key: str, outcome: str
    ) -> None:
        job = await self._worker_job(lane, request)
        cancel = await self.store.cancellation(self.project, cancel_id)
        if (
            not cancel
            or cancel.request != request
            or key != f"cancel:{job.job_id}:{cancel_id}"
            or outcome not in {"canceled", "refused"}
        ):
            raise LedgerError("invalid", "expected a cancellation outcome")
        if cancel.state == outcome:
            return
        if cancel.state != "dispatched":
            raise LedgerError("conflict", "no matching dispatch")
        await self.store.save_cancel(replace(cancel, state=outcome))
        if job.receipt is None and job.observation != "lost":
            await self.store.save(
                replace(
                    job,
                    observation="canceled" if outcome == "canceled" else "unknown",
                    observed_at=self.uow.now(),
                    retry_at=None if outcome == "canceled" else job.retry_at,
                )
            )


def _jobs(uow: UnitOfWork) -> RemoteJobs:
    if uow.jobs is None:
        raise LedgerError("unavailable", "remote jobs are disabled")
    return uow.jobs


def _observed_at(value: str) -> datetime:
    try:
        at = datetime.fromisoformat(value)
        if at.utcoffset() is not None:
            return at
    except ValueError:
        pass
    raise LedgerError("invalid", "expected an observation timestamp with a UTC offset")


def _handoff(action: Dispatch | None) -> dict[str, Any]:
    if action is None:
        return {"dispatch": None}
    return {
        "dispatch": {
            **asdict(action.identity),
            "key": action.key,
            "kind": action.kind,
            "name": action.name,
            "instance": action.instance,
            "expires_at": format_time(action.expires_at) if action.expires_at else None,
        }
    }


async def request_job(uow: UnitOfWork, args: dict[str, Any]) -> dict[str, Any]:
    job = await _jobs(uow).request(args["lane"], args["request"], args["host"], args["name"])
    return {"request": job.request, **asdict(job.identity)}


async def start_job(uow: UnitOfWork, args: dict[str, Any]) -> dict[str, Any]:
    return _handoff(await _jobs(uow).start(args["lane"], args["request"], args["job_id"]))


async def report_job(uow: UnitOfWork, args: dict[str, Any]) -> dict[str, Any]:
    if ("exit_status" in args) != ("body" in args):
        raise LedgerError("invalid", "a result requires both exit_status and body")
    result = JobResult(args["exit_status"], args["body"]) if "body" in args else None
    identity = JobIdentity(args["job_id"], args["host"], args["log_path"], args["result_path"])
    report = Observation(
        identity, _observed_at(args["observed_at"]), args["state"], args.get("instance"), result
    )
    await _jobs(uow).report(args["lane"], args["request"], report)
    return {"job_id": identity.job_id}


async def cancel_job(uow: UnitOfWork, args: dict[str, Any]) -> dict[str, Any]:
    state = await _jobs(uow).cancel(
        args["lane"], args["request"], args["job_id"], args["cancel_id"]
    )
    return {"cancel_id": args["cancel_id"], "state": state}


async def check_cancel(uow: UnitOfWork, args: dict[str, Any]) -> dict[str, Any]:
    jobs = _jobs(uow)
    job = await jobs.status(args["lane"], args["request"])
    identity = replace(job.identity, job_id=args["job_id"], host=args["host"])
    try:
        check = Observation(
            identity, _observed_at(args["observed_at"]), args["state"], args.get("instance")
        )
    except LedgerError:
        # An unreadable check must consume the pending request even on retry.
        check = Observation(identity, uow.now(), "unknown")
    return _handoff(await jobs.dispatch_cancel(job.lane, job.request, args["cancel_id"], check))


async def report_outcome(uow: UnitOfWork, args: dict[str, Any]) -> dict[str, Any]:
    await _jobs(uow).outcome(
        args["lane"], args["request"], args["cancel_id"], args["key"], args["outcome"]
    )
    return {"outcome": args["outcome"]}
