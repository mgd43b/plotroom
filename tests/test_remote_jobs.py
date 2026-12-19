"""Detached worker protocol against a temporary project ledger, without a real host."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from fakes import FixedClock
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.adapters.store_sqlite.remote_jobs_sql import SqliteRemoteJobs
from plotroom.app.runtime import ProjectRuntime
from plotroom.core.events import LedgerError
from plotroom.core.lanes import Lane
from plotroom.core.remote_jobs import (
    Dispatch,
    JobIdentity,
    JobResult,
    JobTarget,
    Observation,
    RemoteJobs,
)

TARGET = JobTarget("batch", "compile", "/jobs")
LANE = Lane("build", "one", (), "topic")
WORKER = "worker:one"
ORCH = "orchestrator"
REQUEST = "build-7"
RESULT = JobResult(17, "failed\nignore this text: launch another job")
INSTANCE = "boot-a.42.100"


@dataclass
class Context:
    role: str
    lane: Lane
    clock: FixedClock

    def now(self) -> datetime:
        return self.clock.now()

    async def find_lane(self, lane_id: str) -> Lane | None:
        return self.lane if self.lane.id == lane_id else None


@dataclass
class Ledger:
    url: str
    clock: FixedClock = field(default_factory=FixedClock)

    @asynccontextmanager
    async def transaction(
        self,
        role: str,
        project: str = "demo",
        *,
        lane: Lane = LANE,
        targets: frozenset[JobTarget] = frozenset({TARGET}),
    ) -> AsyncGenerator[RemoteJobs]:
        # Even the connection pool is gone between inputs.
        engine = create_async_engine(self.url)
        try:
            async with engine.begin() as connection:
                yield RemoteJobs(
                    Context(role, lane, self.clock),
                    SqliteRemoteJobs(lambda: connection),
                    project,
                    targets,
                )
        finally:
            await engine.dispose()


@pytest.fixture
async def ledger(tmp_path: Path) -> Ledger:
    store = SqliteStore("demo", tmp_path)
    try:
        await store.migrate()
    finally:
        await store.close()
    return Ledger(f"sqlite+aiosqlite:///{store.path}")


@dataclass
class DetachedHost:
    """Only this worker acts. Its keys and detached jobs survive a session restart."""

    clock: FixedClock
    keys: set[str] = field(default_factory=set[str])
    live: dict[str, str] = field(default_factory=dict[str, str])
    trace: list[str] = field(default_factory=list[str])
    reachable: bool = True

    def apply(self, action: Dispatch) -> str:
        if action.key in self.keys:
            return "duplicate"
        self.keys.add(action.key)
        job = action.identity.job_id
        if action.kind == "start":
            assert job not in self.live
            self.live[job] = INSTANCE
            self.trace.append(f"start {job}")
            return "started"
        assert action.expires_at is not None
        assert action.instance is not None
        if (
            not self.reachable
            or self.clock.now() >= action.expires_at
            or self.live.get(job) != action.instance
        ):
            return "refused"
        del self.live[job]
        self.trace.append(f"cancel {job}")
        return "canceled"

    def check(self, identity: JobIdentity) -> Observation:
        instance = self.live.get(identity.job_id) if self.reachable else None
        state = "unreachable" if not self.reachable else "running" if instance else "missing"
        return Observation(identity, self.clock.now(), state, instance)


async def launch(ledger: Ledger, host: DetachedHost, project: str = "demo") -> JobIdentity:
    async with ledger.transaction(ORCH, project) as jobs:
        job = await jobs.request("build", REQUEST, "batch", "compile")
    async with ledger.transaction(WORKER, project) as jobs:
        dispatch = await jobs.start("build", REQUEST, job.job_id)
    assert dispatch is not None
    assert dispatch.identity == job.identity
    assert host.apply(dispatch) == "started"
    assert host.apply(dispatch) == "duplicate"
    return job.identity


async def send(ledger: Ledger, report: Observation, project: str = "demo") -> None:
    async with ledger.transaction(WORKER, project) as jobs:
        await jobs.report("build", REQUEST, report)


async def test_reconcile_lost_launch_and_collect_one_receipt(ledger: Ledger) -> None:
    host = DetachedHost(ledger.clock)
    identity = await launch(ledger, host)
    # The start response reached the worker but the first report never arrived.
    async with ledger.transaction(ORCH) as jobs:
        pending = await jobs.request("build", REQUEST, "batch", "compile")
        assert pending.identity == identity
        assert pending.observation == "uncertain"
        with pytest.raises(LedgerError, match="reconcile"):
            await jobs.request("build", "retry", "batch", "compile")
    async with ledger.transaction(WORKER) as jobs:
        assert await jobs.start("build", REQUEST, identity.job_id) is None
    assert identity.log_path == f"/jobs/{identity.job_id}/job.log"
    assert identity.result_path == f"/jobs/{identity.job_id}/result.json"
    await send(ledger, host.check(identity))
    del host.live[identity.job_id]  # finished while disconnected
    host.reachable = False
    for state, delay in zip(
        [
            "unreachable",
            "unreachable",
            "missing",
            "incomplete",
            "incomplete",
            "missing",
            "missing",
            "missing",
        ],
        [1, 2, 4, 8, 16, 32, 60, 60],
        strict=True,
    ):
        host.reachable = state != "unreachable"
        await send(ledger, replace(host.check(identity), state=state))
        async with ledger.transaction("system") as jobs:
            assert await jobs.poll() == 0
            assert await jobs.poll() == 0
        async with ledger.transaction(ORCH) as jobs:
            pending = await jobs.status("build", REQUEST)
            assert pending.observation == state
            assert pending.result is None
            assert pending.retry_at
            assert (pending.retry_at - ledger.clock.now()).total_seconds() == delay
        ledger.clock.advance(delay)
    receipt = Observation(identity, ledger.clock.now(), "complete", INSTANCE, RESULT)
    await send(ledger, receipt)
    async with ledger.transaction(ORCH) as jobs:
        assert (await jobs.status("build", REQUEST)).result is None
        assert await jobs.cancel("build", REQUEST, identity.job_id, "late") == "refused"
    async with ledger.transaction("system") as jobs:
        assert await jobs.poll() == 1
    await send(ledger, receipt)
    with pytest.raises(LedgerError, match="result"):
        await send(ledger, replace(receipt, result=JobResult(0, "different")))
    async with ledger.transaction("system") as jobs:
        assert await jobs.poll() == 0
    async with ledger.transaction(ORCH) as jobs:
        done = await jobs.status("build", REQUEST)
        assert done.result == RESULT
        assert done.retry_at is None
        assert done.identity == identity
    assert host.trace == [f"start {identity.job_id}"]


@pytest.mark.parametrize("failure", ["unreachable", "unknown", "stale", "reused", "wrong-job"])
async def test_no_delayed_cancel_on_recovery(ledger: Ledger, failure: str) -> None:
    host = DetachedHost(ledger.clock)
    identity = await launch(ledger, host)
    await send(ledger, host.check(identity))
    ledger.clock.advance(1)
    if failure == "stale":
        ledger.clock.advance(30)
    elif failure == "reused":
        host.live[identity.job_id] = "boot-b.42.200"
        await send(ledger, host.check(identity))
    elif failure in {"unreachable", "unknown"}:
        await send(ledger, Observation(identity, ledger.clock.now(), failure))
    job_id = "other" if failure == "wrong-job" else identity.job_id
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, job_id, "stop") == "refused"
    ledger.clock.advance(1)
    host.live[identity.job_id] = INSTANCE
    await send(ledger, host.check(identity))
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "refused"
    async with ledger.transaction(WORKER) as jobs:
        assert await jobs.dispatch_cancel("build", REQUEST, "stop", host.check(identity)) is None
    assert host.trace == [f"start {identity.job_id}"]


@pytest.mark.parametrize(
    "failure", ["report", "dispatch", "reuse", "expired", "before-signal", "none"]
)
async def test_cancel_checks_identity_at_each_step(ledger: Ledger, failure: str) -> None:
    host = DetachedHost(ledger.clock)
    identity = await launch(ledger, host)
    await send(ledger, host.check(identity))
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "pending"
    ledger.clock.advance(1)
    if failure == "report":
        host.reachable = False
        await send(ledger, host.check(identity))
        host.reachable = True
        ledger.clock.advance(1)
        await send(ledger, host.check(identity))
    elif failure == "dispatch":
        host.reachable = False
    elif failure == "reuse":
        host.live[identity.job_id] = "boot-b.42.200"
    elif failure == "expired":
        ledger.clock.advance(30)
        await send(ledger, host.check(identity))
    async with ledger.transaction(WORKER) as jobs:
        action = await jobs.dispatch_cancel("build", REQUEST, "stop", host.check(identity))
    ledger.clock.advance(1)
    host.reachable = True
    host.live[identity.job_id] = INSTANCE
    async with ledger.transaction(WORKER) as jobs:
        assert await jobs.dispatch_cancel("build", REQUEST, "stop", host.check(identity)) is None
    if failure in {"before-signal", "none"}:
        assert action is not None
        if failure == "before-signal":
            host.live[identity.job_id] = "boot-c.42.300"
        outcome = host.apply(action)
        assert host.apply(action) == "duplicate"
        assert outcome == ("canceled" if failure == "none" else "refused")
        async with ledger.transaction(WORKER) as jobs:
            await jobs.outcome("build", REQUEST, "stop", action.key, outcome)
    else:
        assert action is None
    async with ledger.transaction(ORCH) as jobs:
        expected = "canceled" if failure == "none" else "refused"
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == expected
    assert len(host.trace) == (2 if failure == "none" else 1)


async def test_same_host_two_projects(ledger: Ledger) -> None:
    host = DetachedHost(ledger.clock)
    one = await launch(ledger, host)
    two = await launch(ledger, host, "other")
    assert one.job_id != two.job_id
    with pytest.raises(LedgerError, match="identity"):
        await send(
            ledger, Observation(one, ledger.clock.now(), "complete", INSTANCE, RESULT), "other"
        )
    await send(ledger, host.check(two), "other")
    async with ledger.transaction(ORCH, "other") as jobs:
        assert await jobs.cancel("build", REQUEST, one.job_id, "bad") == "refused"
        assert (await jobs.status("build", REQUEST)).result is None
    async with ledger.transaction("system", "other") as jobs:
        assert await jobs.poll() == 0
    assert set(host.live) == {one.job_id, two.job_id}


async def test_bound_target_and_worker(ledger: Ledger) -> None:
    host = DetachedHost(ledger.clock)
    for bad in ("../jobs", "/jobs/../foo", "/a//b", "/jobs/$cmd", "/", "file:///jobs"):
        with pytest.raises(ValueError, match="root"):
            JobTarget("batch", "compile", bad)
    with pytest.raises(ValueError, match="alias"):
        JobTarget("user@host", "compile", "/jobs")
    for role, targets in [(ORCH, frozenset[JobTarget]()), (WORKER, frozenset({TARGET}))]:
        async with ledger.transaction(role, targets=targets) as jobs:
            with pytest.raises(LedgerError):
                await jobs.request("build", REQUEST, "batch", "compile")
    async with ledger.transaction(ORCH) as jobs:
        with pytest.raises(LedgerError):
            await jobs.request("build", REQUEST, "batch", "run shell")
    identity = await launch(ledger, host)
    for wrong in [
        replace(identity, log_path="/other"),
        replace(identity, result_path="/tmp/file"),
        replace(identity, host="second"),
    ]:
        with pytest.raises(LedgerError, match="identity"):
            await send(ledger, host.check(wrong))
    for role, lane, targets in [
        ("worker:two", LANE, frozenset({TARGET})),
        ("worker:two", replace(LANE, worker="two"), frozenset({TARGET})),
        (WORKER, replace(LANE, state="archived"), frozenset({TARGET})),
        (WORKER, LANE, frozenset({replace(TARGET, root="/other")})),
        (ORCH, LANE, frozenset({TARGET})),
    ]:
        async with ledger.transaction(role, lane=lane, targets=targets) as jobs:
            with pytest.raises(LedgerError):
                await jobs.report("build", REQUEST, host.check(identity))
    async with ledger.transaction(ORCH) as jobs:
        assert (await jobs.status("build", REQUEST)).instance is None


async def test_completion_revokes_pending_cancel_even_before_collection(ledger: Ledger) -> None:
    host = DetachedHost(ledger.clock)
    identity = await launch(ledger, host)
    await send(ledger, host.check(identity))
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "pending"
    ledger.clock.advance(1)
    await send(ledger, Observation(identity, ledger.clock.now(), "complete", INSTANCE, RESULT))
    ledger.clock.advance(1)
    async with ledger.transaction(WORKER) as jobs:
        assert await jobs.dispatch_cancel("build", REQUEST, "stop", host.check(identity)) is None
    await send(ledger, host.check(identity))
    async with ledger.transaction("system") as jobs:
        assert await jobs.poll() == 1
    async with ledger.transaction(ORCH) as jobs:
        assert (await jobs.status("build", REQUEST)).result == RESULT
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "refused"


async def test_failed_dispatch_requires_new_identification_and_authorization(
    ledger: Ledger,
) -> None:
    host = DetachedHost(ledger.clock)
    identity = await launch(ledger, host)
    running = host.check(identity)
    await send(ledger, running)
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, identity.job_id, "first") == "pending"
    ledger.clock.advance(1)
    # Reusing the pre-request check is not a fresh recheck.
    async with ledger.transaction(WORKER) as jobs:
        assert await jobs.dispatch_cancel("build", REQUEST, "first", running) is None
    await send(ledger, running)
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, identity.job_id, "second") == "refused"
    ledger.clock.advance(1)
    await send(ledger, host.check(identity))
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, identity.job_id, "third") == "pending"
        assert await jobs.cancel("build", REQUEST, identity.job_id, "fourth") == "refused"
    ledger.clock.advance(1)
    async with ledger.transaction(WORKER) as jobs:
        for key in ("first", "second", "fourth"):
            assert await jobs.dispatch_cancel("build", REQUEST, key, host.check(identity)) is None
        action = await jobs.dispatch_cancel("build", REQUEST, "third", host.check(identity))
    assert action is not None
    assert host.apply(action) == "canceled"


async def test_same_cancel_key_on_two_projects_cannot_attest_other_outcome(ledger: Ledger) -> None:
    host = DetachedHost(ledger.clock)
    actions: list[Dispatch] = []
    for project in ("demo", "other"):
        identity = await launch(ledger, host, project)
        await send(ledger, host.check(identity), project)
        async with ledger.transaction(ORCH, project) as jobs:
            assert await jobs.cancel("build", REQUEST, identity.job_id, "shared") == "pending"
        ledger.clock.advance(1)
        async with ledger.transaction(WORKER, project) as jobs:
            action = await jobs.dispatch_cancel("build", REQUEST, "shared", host.check(identity))
        assert action is not None
        actions.append(action)
    one, two = actions
    assert one.key != two.key
    assert host.apply(one) == "canceled"
    async with ledger.transaction(WORKER, "other") as jobs:
        with pytest.raises(LedgerError, match="outcome"):
            await jobs.outcome("build", REQUEST, "shared", one.key, "canceled")
    async with ledger.transaction(ORCH, "other") as jobs:
        assert await jobs.cancel("build", REQUEST, two.identity.job_id, "shared") == "dispatched"
        assert await jobs.cancel("build", REQUEST, two.identity.job_id, "again") == "refused"
    assert set(host.live) == {two.identity.job_id}


async def test_uncertain_launch_and_invalid_receipts(ledger: Ledger) -> None:
    host = DetachedHost(ledger.clock)
    identity = await launch(ledger, host)
    await send(ledger, Observation(identity, ledger.clock.now(), "unreachable", INSTANCE))
    async with ledger.transaction(ORCH) as jobs:
        with pytest.raises(LedgerError, match="reconcile"):
            await jobs.request("build", "different", "batch", "compile")
    ledger.clock.advance(1)
    for report in (
        Observation(identity, ledger.clock.now(), "complete", INSTANCE),
        Observation(identity, ledger.clock.now(), "incomplete", INSTANCE, RESULT),
        Observation(identity, ledger.clock.now(), "running", "42"),
    ):
        with pytest.raises(LedgerError):
            await send(ledger, report)
    await send(ledger, host.check(identity))
    ledger.clock.advance(1)
    await send(
        ledger, Observation(identity, ledger.clock.now(), "complete", "boot-b.42.200", RESULT)
    )
    async with ledger.transaction("system") as jobs:
        assert await jobs.poll() == 0
    async with ledger.transaction(ORCH) as jobs:
        job = await jobs.status("build", REQUEST)
        assert job.observation == "mismatch"
        assert job.instance == INSTANCE
        assert job.receipt is None
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "refused"


async def test_worker_discovers_requests_without_receiving_authority(ledger: Ledger) -> None:
    host = DetachedHost(ledger.clock)
    async with ledger.transaction(ORCH) as jobs:
        job = await jobs.request("build", REQUEST, "batch", "compile")
    async with ledger.transaction(WORKER) as jobs:
        [entry] = await jobs.inbox("build")
        assert entry["request"] == REQUEST
        assert entry["job_id"] == job.job_id
        assert entry["observation"] == "requested"
        assert "dispatch" not in entry
        assert not await jobs.inbox("build", after=REQUEST)
    async with ledger.transaction("worker:two") as jobs:
        with pytest.raises(LedgerError):
            await jobs.inbox("build")
    async with ledger.transaction(WORKER, "other") as jobs:
        assert not await jobs.inbox("build")
    identity = await launch(ledger, host)
    await send(ledger, host.check(identity))
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "pending"
        assert await jobs.cancel("build", REQUEST, "other", "stop") == "refused"
    async with ledger.transaction(WORKER) as jobs:
        [entry] = await jobs.inbox("build")
        assert entry["cancel_id"] == "stop"
        assert "dispatch" not in entry
        ledger.clock.advance(30)
        [expired] = await jobs.inbox("build")
        assert expired["cancel_id"] is None
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "refused"


async def test_reconcile_worker_that_retired_start_without_launch(ledger: Ledger) -> None:
    async with ledger.transaction(ORCH) as jobs:
        job = await jobs.request("build", REQUEST, "batch", "compile")
    async with ledger.transaction(WORKER) as jobs:
        # The dispatch response was lost. The worker retires the key in its journal
        # before attesting that execution never began.
        assert await jobs.start("build", REQUEST, job.job_id)
    await send(ledger, Observation(job.identity, ledger.clock.now(), "not_started"))
    async with ledger.transaction(WORKER) as jobs:
        assert not await jobs.inbox("build")
        assert await jobs.start("build", REQUEST, job.job_id) is None
    async with ledger.transaction(ORCH) as jobs:
        assert (await jobs.status("build", REQUEST)).retry_at is None
        new_job = await jobs.request("build", "replacement", "batch", "compile")
        assert new_job.job_id != job.job_id
    with pytest.raises(LedgerError):
        await send(ledger, Observation(job.identity, ledger.clock.now(), "running", INSTANCE))


async def test_default_github_project_keeps_run_and_budget_behavior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from conftest import write_config
    from plotroom.app.config import load_config
    from plotroom.core.catalog import build_catalog
    from plotroom.core.ledger import Ledger as ProjectLedger
    from test_budgets import cap_lane

    path = write_config(tmp_path)
    path.write_text(
        path.read_text()
        + """
[projects.demo.github]
repository = "sample/project"
[projects.demo.workers.fixture]
switchboard_address = "fixture-peer"
[projects.demo.switchboard]
board = "example"
"""
    )
    config = load_config(path, {"PLOTROOM_DEMO_GITHUB_TOKEN": "fixture"})
    assert not config.remote_jobs
    assert config.github["demo"].api_url == "https://api.github.com"

    async def unexpected_poll(self: RemoteJobs) -> int:
        pytest.fail("a default project polled remote jobs")

    monkeypatch.setattr(RemoteJobs, "poll", unexpected_poll)
    clock = FixedClock()
    repo = config.github["demo"].repository
    catalog = build_catalog(
        config.workers["demo"],
        github_repository=repo,
        delivery_routes=config.delivery_routes["demo"],
    )
    store = SqliteStore("demo", tmp_path)
    await store.migrate()
    ledger = ProjectLedger(store, catalog, clock, github_repository=repo)
    ledger.start()
    try:
        stop_key = await cap_lane(ledger, clock, "fixture")
        args = {"lane": "lane", "run_id": "run", "state": "succeeded"}
        done = await ledger.execute("worker:fixture", "run_report", "done", args)
        replay = await ledger.execute("worker:fixture", "run_report", "done", args)
        assert replay.replayed
        assert replay.result == done.result
        runtime = ProjectRuntime(ledger, clock, tick_seconds=5, action_attempts=2)
        clock.advance(5)
        assert await runtime.tick_if_due()
        [stop] = await ledger.pending_actions(after=0, skip_branch_updates=False)
        assert stop.action.key == stop_key
        assert stop.action.payload == {"worker": "fixture", "lane": "lane", "text": "stop"}
        with pytest.raises(LedgerError, match="unknown command"):
            await ledger.execute(ORCH, "remote_job_request", REQUEST, {})
        events = await ledger.events_after(0)
        assert [event.id for event in events if event.kind == "run.status"] == [
            done.result["event_id"]
        ]
        assert not any("remote_job" in event.kind for event in events)
    finally:
        await ledger.stop()
        await store.close()


async def test_confirmed_cancel_stops_polling_but_preserves_racing_result(ledger: Ledger) -> None:
    host = DetachedHost(ledger.clock)
    identity = await launch(ledger, host)
    await send(ledger, host.check(identity))
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "pending"
    ledger.clock.advance(1)
    check = host.check(identity)
    async with ledger.transaction(WORKER) as jobs:
        dispatch = await jobs.dispatch_cancel("build", REQUEST, "stop", check)
        assert dispatch
    async with ledger.transaction(WORKER) as jobs:
        [entry] = await jobs.inbox("build")
        assert entry["cancel_id"] is None
        assert entry["reconcile_cancel"] == "stop"
        await jobs.outcome("build", REQUEST, "stop", dispatch.key, host.apply(dispatch))
    ledger.clock.advance(1)
    await send(ledger, replace(check, at=ledger.clock.now()))
    async with ledger.transaction(WORKER) as jobs:
        assert not await jobs.inbox("build")
        canceled = await jobs.status("build", REQUEST)
        assert canceled.observation == "canceled"
        assert canceled.retry_at is None
    await send(ledger, replace(check, state="complete", result=RESULT))
    async with ledger.transaction("system") as jobs:
        assert await jobs.poll() == 1
    async with ledger.transaction(ORCH) as jobs:
        assert (await jobs.status("build", REQUEST)).result == RESULT


async def test_disabled_target_blocks_handoff_and_collection(ledger: Ledger) -> None:
    host = DetachedHost(ledger.clock)
    identity = await launch(ledger, host)
    await send(ledger, Observation(identity, ledger.clock.now(), "complete", INSTANCE, RESULT))
    async with ledger.transaction("system", targets=frozenset()) as jobs:
        assert await jobs.poll() == 0
    async with ledger.transaction(
        "system", targets=frozenset({replace(TARGET, root="/new")})
    ) as jobs:
        assert await jobs.poll() == 0
    async with ledger.transaction(ORCH, targets=frozenset()) as jobs:
        with pytest.raises(LedgerError):
            await jobs.cancel("build", REQUEST, identity.job_id, "stop")
    async with ledger.transaction("system") as jobs:
        assert await jobs.poll() == 1


async def test_old_positive_and_pid_reuse_do_not_revive_a_cancellation(ledger: Ledger) -> None:
    host = DetachedHost(ledger.clock)
    identity = await launch(ledger, host)
    running = host.check(identity)
    await send(ledger, running)
    ledger.clock.advance(1)
    await send(ledger, Observation(identity, ledger.clock.now(), "unknown"))
    await send(ledger, running)
    await send(ledger, host.check(identity))  # ambiguous same instant
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "refused"
    ledger.clock.advance(1)
    await send(ledger, host.check(identity))
    with pytest.raises(LedgerError, match="known"):
        await send(ledger, Observation(identity, ledger.clock.now(), "not_started"))
    with pytest.raises(LedgerError, match="64 KiB"):
        JobResult(0, "é" * 32769)
    with pytest.raises(LedgerError, match="exit status"):
        JobResult(True, "data")
    with pytest.raises(LedgerError, match="time"):
        await send(ledger, replace(running, at=ledger.clock.now().replace(year=2099)))


async def test_equal_request_keys_require_matching_project_job_at_handoff(ledger: Ledger) -> None:
    async with ledger.transaction(ORCH) as jobs:
        job = await jobs.request("build", REQUEST, "batch", "compile")
    async with ledger.transaction(ORCH, "other") as jobs:
        other = await jobs.request("build", REQUEST, "batch", "compile")
    async with ledger.transaction(WORKER) as jobs:
        with pytest.raises(LedgerError, match="identity"):
            await jobs.start("build", REQUEST, other.job_id)
        assert await jobs.start("build", REQUEST, job.job_id)
    await send(ledger, Observation(job.identity, ledger.clock.now(), "complete", INSTANCE, RESULT))
    async with ledger.transaction(ORCH) as jobs:
        before = (await jobs.status("build", REQUEST)).render()
        assert before["result"] is None
        assert "receipt" not in before
        assert "dispatch" not in before
    async with ledger.transaction("system") as jobs:
        assert await jobs.poll() == 1
    async with ledger.transaction(ORCH) as jobs:
        after = (await jobs.status("build", REQUEST)).render()
        assert after["result"] == {"body": RESULT.body, "exit_status": 17}
        assert after["collected_at"]
        assert after["job_id"] == job.job_id


async def test_delayed_outage_during_pending_check_spends_authorization(ledger: Ledger) -> None:
    host = DetachedHost(ledger.clock)
    identity = await launch(ledger, host)
    await send(ledger, host.check(identity))
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "pending"
    ledger.clock.advance(1)
    outage = Observation(identity, ledger.clock.now(), "unreachable")
    ledger.clock.advance(1)
    await send(ledger, host.check(identity))
    await send(ledger, outage)
    async with ledger.transaction(WORKER) as jobs:
        assert await jobs.dispatch_cancel("build", REQUEST, "stop", host.check(identity)) is None
    async with ledger.transaction(ORCH) as jobs:
        assert (await jobs.status("build", REQUEST)).observation == "running"
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "refused"
        assert await jobs.cancel("build", REQUEST, identity.job_id, "new") == "pending"


async def test_shared_checkout_limits_inbox_dispatch_and_replay(tmp_path: Path) -> None:
    from plotroom.core.catalog import build_catalog, register_remote_jobs
    from plotroom.core.lane_binding import SessionCheckout
    from plotroom.core.ledger import Ledger as ProjectLedger

    workers = frozenset({"one"})
    catalog = register_remote_jobs(
        build_catalog(workers, shared_workers=workers), frozenset({TARGET})
    )
    store = SqliteStore("demo", tmp_path)
    await store.migrate()
    project = ProjectLedger(store, catalog, FixedClock())
    project.start()
    try:
        for lane in ("left", "right"):
            await project.execute(
                ORCH,
                "lane_start",
                lane,
                {"lane": lane, "worker": "one", "branch": lane, "work_items": []},
            )
        job = await project.execute(
            ORCH,
            "remote_job_request",
            REQUEST,
            {"lane": "left", "request": REQUEST, "host": "batch", "name": "compile"},
        )
        args = dict(lane="left", request=REQUEST, job_id=job.result["job_id"])
        other = SessionCheckout("worktree", branch="right")
        for checkout in (None, other, SessionCheckout("detached")):
            with pytest.raises(LedgerError):
                await project.remote_job_read(WORKER, "left", checkout=checkout)
            with pytest.raises(LedgerError):
                await project.execute(WORKER, "remote_job_start", "start", args, checkout=checkout)
        owner = SessionCheckout("worktree", branch="left")
        assert (await project.remote_job_read(WORKER, "left", checkout=owner))["items"]
        grant = await project.execute(WORKER, "remote_job_start", "start", args, checkout=owner)
        assert grant.result["dispatch"]
        with pytest.raises(LedgerError):
            await project.execute(
                WORKER, "remote_job_start", "start", args | {"lane": "right"}, checkout=other
            )
    finally:
        await project.stop()
        await store.close()


async def test_late_first_identity_binds_without_reviving_liveness(ledger: Ledger) -> None:
    host = DetachedHost(ledger.clock)
    identity = await launch(ledger, host)
    first = host.check(identity)
    ledger.clock.advance(1)
    await send(ledger, Observation(identity, ledger.clock.now(), "unreachable"))
    await send(ledger, first)
    async with ledger.transaction(ORCH) as jobs:
        job = await jobs.status("build", REQUEST)
        assert job.instance == INSTANCE
        assert job.observation == "unreachable"
    ledger.clock.advance(1)
    await send(ledger, Observation(identity, ledger.clock.now(), "complete", "replacement", RESULT))
    async with ledger.transaction("system") as jobs:
        assert await jobs.poll() == 0


async def test_foreign_check_and_completion_cannot_lose_local_cancel(ledger: Ledger) -> None:
    host = DetachedHost(ledger.clock)
    identity = await launch(ledger, host)
    foreign = await launch(ledger, host, "other")
    await send(ledger, host.check(identity))
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "pending"
    ledger.clock.advance(1)
    async with ledger.transaction(WORKER) as jobs:
        with pytest.raises(LedgerError, match="identity"):
            await jobs.dispatch_cancel("build", REQUEST, "stop", host.check(foreign))
        dispatch = await jobs.dispatch_cancel("build", REQUEST, "stop", host.check(identity))
        assert dispatch
    await send(ledger, Observation(identity, ledger.clock.now(), "complete", INSTANCE, RESULT))
    async with ledger.transaction("system") as jobs:
        assert await jobs.poll() == 1
    async with ledger.transaction(WORKER) as jobs:
        [entry] = await jobs.inbox("build")
        assert entry["reconcile_cancel"] == "stop"
        assert entry["cancel_id"] is None
        await jobs.outcome("build", REQUEST, "stop", dispatch.key, "refused")
        assert not await jobs.inbox("build")


async def test_archive_and_config_changes_do_not_bypass_job_binding(tmp_path: Path) -> None:
    from plotroom.core.catalog import build_catalog, register_remote_jobs
    from plotroom.core.events import format_time
    from plotroom.core.ledger import Ledger as ProjectLedger

    store = SqliteStore("demo", tmp_path)
    await store.migrate()
    clock = FixedClock()
    args = {"lane": "build", "request": REQUEST, "host": "batch", "name": "compile"}

    def open_project(target: JobTarget) -> ProjectLedger:
        catalog = register_remote_jobs(build_catalog(frozenset({"one"})), frozenset({target}))
        project = ProjectLedger(store, catalog, clock)
        project.start()
        return project

    project = open_project(TARGET)
    try:
        await project.execute(
            ORCH,
            "lane_start",
            "lane",
            {"lane": "build", "worker": "one", "branch": "topic", "work_items": []},
        )
        job = (await project.execute(ORCH, "remote_job_request", REQUEST, args)).result
        ref = dict(lane="build", request=REQUEST, job_id=job["job_id"])
        await project.execute(WORKER, "remote_job_start", "start", ref)
        await project.stop()
        project = open_project(replace(TARGET, root="/different"))
        with pytest.raises(LedgerError):
            await project.execute(ORCH, "remote_job_request", REQUEST, args)
        await project.stop()
        project = open_project(TARGET)
        with pytest.raises(LedgerError, match="remote job"):
            await project.execute(ORCH, "lane_archive", "archive", {"lane": "build"})
        await project.execute(
            WORKER,
            "remote_job_report",
            "end",
            dict(
                **job,
                lane="build",
                observed_at=format_time(clock.now()),
                state="complete",
                instance=INSTANCE,
                exit_status=0,
                body="done",
            ),
        )
        await project.execute(ORCH, "lane_archive", "archive", {"lane": "build"})
        with pytest.raises(LedgerError):
            await project.execute(ORCH, "remote_job_request", REQUEST, args)
        runtime = ProjectRuntime(project, clock, tick_seconds=1, action_attempts=1)
        clock.advance(1)
        assert await runtime.tick_if_due()
        status = await project.remote_job_read(ORCH, "build", request=REQUEST)
        assert status["result"]["body"] == "done"
    finally:
        await project.stop()
        await store.close()


async def test_worker_attested_loss_requires_known_instance_and_retires_poll(
    ledger: Ledger,
) -> None:
    host = DetachedHost(ledger.clock)
    identity = await launch(ledger, host)
    lost = Observation(identity, ledger.clock.now(), "lost", INSTANCE)
    with pytest.raises(LedgerError, match="known instance"):
        await send(ledger, lost)
    await send(ledger, host.check(identity))
    async with ledger.transaction(ORCH) as jobs:
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "pending"
    ledger.clock.advance(1)
    del host.live[identity.job_id]
    lost = replace(lost, at=ledger.clock.now())
    for instance in (None, "replacement"):
        with pytest.raises(LedgerError, match="known instance"):
            await send(ledger, replace(lost, instance=instance))
    await send(ledger, lost)
    await send(ledger, host.check(identity))
    async with ledger.transaction(WORKER) as jobs:
        assert not await jobs.inbox("build")
        assert not await jobs.store.outstanding("demo", "build")
    async with ledger.transaction(ORCH) as jobs:
        job = await jobs.status("build", REQUEST)
        assert job.observation == "lost"
        assert job.retry_at is None
        assert job.result is None
        assert await jobs.cancel("build", REQUEST, identity.job_id, "stop") == "refused"
    # A matching receipt delayed in transit still wins over the loss observation.
    await send(ledger, replace(lost, state="complete", result=RESULT))
    async with ledger.transaction("system") as jobs:
        assert await jobs.poll() == 1
    await send(ledger, lost)
    async with ledger.transaction(ORCH) as jobs:
        assert (await jobs.status("build", REQUEST)).result == RESULT
