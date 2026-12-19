"""An outstanding worker handoff survives removing every job target."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from fakes import FixedClock
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.core.catalog import build_catalog, register_remote_jobs
from plotroom.core.events import LedgerError, format_time
from plotroom.core.ledger import Ledger
from plotroom.core.remote_jobs import Dispatch, JobIdentity, JobTarget, RemoteJobs
from test_archive_settle import ARGS, SETTLE, contents
from test_checklist_lifecycle import LANE, STEPS, prepare
from test_remote_jobs import INSTANCE, ORCH, REQUEST, RESULT, TARGET, DetachedHost
from test_trigger_actions import REPO, ROUTES, pull, runtime

WORKER = "worker:desktop"
ARCHIVES = ["lane_archive", SETTLE]
BASE = {"lane": LANE, "request": REQUEST}


@asynccontextmanager
async def project(
    directory: Path, clock: FixedClock, target: JobTarget | None = None
) -> AsyncGenerator[Ledger]:
    store = SqliteStore("demo", directory)
    await store.migrate()
    catalog = build_catalog(frozenset(ROUTES), github_repository=REPO, delivery_routes=ROUTES)
    if target:
        catalog = register_remote_jobs(catalog, frozenset({target}))
    ledger = Ledger(store, catalog, clock, github_repository=REPO)
    ledger.start()
    try:
        yield ledger
    finally:
        await ledger.stop()
        await store.close()


async def eligible(ledger: Ledger, archive: str) -> dict[str, str]:
    await prepare(ledger, STEPS if archive == SETTLE else [])
    await pull(ledger, 1)
    return ARGS if archive == SETTLE else {"lane": LANE}


async def tick(ledger: Ledger, clock: FixedClock) -> None:
    runner = runtime(ledger, clock)
    clock.advance(60)
    assert await runner.tick_if_due()


async def disabled_tick(ledger: Ledger, clock: FixedClock) -> None:
    with pytest.raises(LedgerError, match="disabled"):
        await ledger.remote_job_read(WORKER, LANE)
    for command in ("remote_job_start", "remote_job_dispatch_cancel"):
        with pytest.raises(LedgerError, match="unknown command"):
            await ledger.execute(WORKER, command, "disabled", BASE)
    with patch.object(RemoteJobs, "poll") as poll:
        await tick(ledger, clock)
        poll.assert_not_called()


@pytest.mark.parametrize("archive", ARCHIVES)
async def test_archive_without_job_tracking(tmp_path: Path, archive: str) -> None:
    clock = FixedClock()
    async with project(tmp_path, clock) as ledger:
        args = await eligible(ledger, archive)
    async with project(tmp_path, clock) as ledger:
        await disabled_tick(ledger, clock)
        result = await ledger.execute(ORCH, archive, "archive", args)
        assert result.result["state"] == "archived"


async def dispatch(ledger: Ledger, host: DetachedHost, action: str) -> tuple[str, dict[str, Any]]:
    """Act once, then disconnect before the worker's final report."""
    request = {**BASE, "host": TARGET.host, "name": TARGET.name}
    job = (await ledger.execute(ORCH, "remote_job_request", REQUEST, request)).result
    ref = {**BASE, "job_id": job["job_id"]}
    grant = (await ledger.execute(WORKER, "remote_job_start", "launch", ref)).result["dispatch"]
    identity = JobIdentity(grant["job_id"], grant["host"], grant["log_path"], grant["result_path"])
    assert host.apply(Dispatch(grant["key"], grant["kind"], identity, grant["name"])) == "started"
    report = {
        **job,
        "lane": LANE,
        "instance": INSTANCE,
        "observed_at": format_time(host.clock.now()),
    }
    complete = {**report, "state": "complete", **asdict(RESULT)}
    if action == "start":
        return "remote_job_report", complete

    await ledger.execute(WORKER, "remote_job_report", "live", {**report, "state": "running"})
    cancel = {**ref, "cancel_id": "stop"}
    await ledger.execute(ORCH, "remote_job_cancel", "stop", cancel)
    host.clock.advance(1)
    check = host.check(identity)
    args = {
        **cancel,
        "host": identity.host,
        "state": check.state,
        "instance": check.instance,
        "observed_at": format_time(check.at),
    }
    grant = (await ledger.execute(WORKER, "remote_job_dispatch_cancel", "check", args)).result[
        "dispatch"
    ]
    stop = Dispatch(
        grant["key"],
        grant["kind"],
        identity,
        grant["name"],
        grant["instance"],
        datetime.fromisoformat(grant["expires_at"]),
    )
    outcome = host.apply(stop)
    assert outcome == "canceled"
    # A racing receipt leaves only the dispatched cancellation blocking archive.
    await ledger.execute(WORKER, "remote_job_report", "finished", complete)
    return "remote_job_outcome", {**BASE, "cancel_id": "stop", "key": stop.key, "outcome": outcome}


@pytest.mark.parametrize("archive", ARCHIVES)
@pytest.mark.parametrize("action", ["start", "cancel"])
async def test_reconcile_after_target_removal(tmp_path: Path, archive: str, action: str) -> None:
    clock = FixedClock()
    host = DetachedHost(clock)
    async with project(tmp_path, clock, TARGET) as ledger:
        args = await eligible(ledger, archive)
        command, response = await dispatch(ledger, host, action)
        [pending] = (await ledger.remote_job_read(WORKER, LANE))["items"]

    async def blocked(ledger: Ledger) -> None:
        before = contents(tmp_path)
        with pytest.raises(LedgerError, match="reconcile outstanding remote jobs") as exc:
            await ledger.execute(ORCH, archive, "archive", args)
        assert exc.value.code == "conflict"
        assert contents(tmp_path) == before

    async with project(tmp_path, clock) as ledger:
        await disabled_tick(ledger, clock)
        await blocked(ledger)
        await ledger.execute(
            ORCH,
            "lane_start",
            "unrelated",
            {"lane": "other", "worker": "relay", "branch": "other", "work_items": []},
        )
        other = await ledger.execute(ORCH, "lane_archive", "retire-other", {"lane": "other"})
        assert other.result["state"] == "archived"
    async with project(tmp_path, clock, replace(TARGET, root="/other")) as ledger:
        assert not (await ledger.remote_job_read(WORKER, LANE))["items"]
        with pytest.raises(LedgerError, match="outside this binding"):
            await ledger.execute(WORKER, command, "answer", response)
        await blocked(ledger)

    cancel_id = "stop" if action == "cancel" else None
    job_id = pending["job_id"]
    keys = [f"start:{job_id}"]
    if cancel_id:
        keys.append(f"cancel:{job_id}:{cancel_id}")
    async with project(tmp_path, clock, TARGET) as ledger:
        assert (await ledger.remote_job_read(WORKER, LANE))["items"] == [pending]
        assert pending["reconcile_cancel"] == cancel_id
        grants = [
            event
            for event in await ledger.events_after(0)
            if event.kind in {"core.remote_job_start", "core.remote_job_dispatch_cancel"}
        ]
        assert [event.fields["result"]["dispatch"]["key"] for event in grants] == keys
        for event in grants:
            retry = await ledger.execute(
                WORKER,
                event.kind.removeprefix("core."),
                event.fields["request_id"],
                event.fields["args"],
            )
            assert retry.replayed
            assert retry.result["dispatch"] is None
        await ledger.execute(WORKER, command, "answer", response)
        await tick(ledger, clock)
        done = await ledger.remote_job_read(ORCH, LANE, request=REQUEST, cancel_id=cancel_id)
        assert done["result"] == asdict(RESULT)
        assert done["instance"] == INSTANCE
        assert done["job_id"] == job_id
        if cancel_id:
            assert done["cancel_state"] == "canceled"

    async with project(tmp_path, clock, TARGET) as ledger:
        retry = await ledger.execute(WORKER, command, "answer", response)
        assert retry.replayed
        [answer] = [
            event
            for event in await ledger.events_after(0)
            if event.kind == f"core.{command}" and event.fields["request_id"] == "answer"
        ]
        assert answer.fields["args"] == response
        await tick(ledger, clock)
        assert (
            await ledger.remote_job_read(ORCH, LANE, request=REQUEST, cancel_id=cancel_id) == done
        )
        assert not (await ledger.remote_job_read(WORKER, LANE))["items"]
        result = await ledger.execute(ORCH, archive, "archive", args)
        assert result.result["state"] == "archived"
    assert host.keys == set(keys)
    assert host.trace == [f"start {job_id}"] + ([f"cancel {job_id}"] if cancel_id else [])
