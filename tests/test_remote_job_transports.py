"""Exercise authenticated worker handoffs and recovery over HTTP and stdio."""

from pathlib import Path
from typing import Any

import pytest

from conftest import write_config
from fakes import FixedClock
from plotroom.app.config import ConfigError, load_config
from plotroom.app.runtime import ProjectRuntime
from plotroom.core.events import format_time
from test_epic3_e2e import LocalPlotroom, tools
from test_epic3_e2e import local_plotroom as local_plotroom

TARGET = """
[[projects.demo.remote_jobs]]
host = "batch"
name = "compile"
root = "/jobs"
"""


@pytest.mark.parametrize(
    "settings",
    [
        "[projects.demo.remote_jobs]",
        TARGET + 'command = "echo"',
        TARGET + TARGET,
        TARGET.replace("/jobs", "/jobs/../other"),
        TARGET.replace("batch", "user@host"),
        TARGET.replace('"/jobs"', "1"),
        TARGET.replace("compile", "compile && stop"),
    ],
)
def test_invalid_job_settings(tmp_path: Path, settings: str) -> None:
    config = write_config(tmp_path)
    config.write_text(config.read_text() + "\n" + settings)
    with pytest.raises(ConfigError, match="remote_jobs"):
        load_config(config, {})


@pytest.mark.parametrize("transport", ["http", "stdio"])
async def test_authenticated_recovery(
    local_plotroom: LocalPlotroom, transport: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = local_plotroom.config
    clock = FixedClock()
    monkeypatch.setattr("test_epic3_e2e.FixedClock", lambda: clock)
    config.write_text(config.read_text() + TARGET)
    target = dict(lane="bench", host="batch", name="compile")
    async with local_plotroom.serve() as (endpoint, ledger):
        async with tools(endpoint, transport) as call:
            await call(
                "lane_start",
                request_id="lane",
                lane="bench",
                worker="relay",
                branch="topic",
                work_items=[],
            )
            job = await call("remote_job_request", request_id="first", **target)
            assert await call("remote_job_request", request_id="first", **target) == job
            await call(
                "remote_job_request",
                request_id="first",
                error="conflict",
                **(target | {"host": "other"}),
            )
            await call(
                "remote_job_request",
                request_id="outside",
                error="forbidden",
                **(target | {"host": "other"}),
            )
            ref = dict(lane="bench", request="first", job_id=job["job_id"])
            await call("remote_job_start", request_id="take", error="forbidden", **ref)
        async with tools(endpoint, transport, token=endpoint.worker) as worker:
            await worker("remote_job_request", request_id="denied", error="forbidden", **target)
            [pending] = (await worker("remote_job_inbox", lane="bench"))["items"]
            assert pending["job_id"] == job["job_id"]
            grant = await worker("remote_job_start", request_id="take", **ref)
            assert grant["dispatch"]["key"] == f"start:{job['job_id']}"
            # Lose the first report and disconnect.
    async with local_plotroom.serve() as (endpoint, ledger):
        async with tools(endpoint, transport, token=endpoint.worker) as worker:
            for key in ("take", "again"):
                assert (await worker("remote_job_start", request_id=key, **ref))["dispatch"] is None
            report: dict[str, Any] = dict(lane="bench", observed_at=format_time(clock.now()), **job)
            await worker(
                "remote_job_report",
                request_id="path",
                state="unknown",
                error="conflict",
                **(report | {"log_path": "/jobs/../file"}),
            )
            await worker("remote_job_report", request_id="lost", state="unreachable", **report)
            await worker("remote_job_cancel", request_id="blind", error="forbidden", **ref)
        async with tools(endpoint, transport) as call:
            refusal = await call("remote_job_cancel", request_id="blind", **ref)
            assert refusal["state"] == "refused"
        clock.advance(1)
        report.update(observed_at=format_time(clock.now()), instance="boot.42.1")
        async with tools(endpoint, transport, token=endpoint.worker) as worker:
            await worker("remote_job_report", request_id="live", state="running", **report)
        async with tools(endpoint, transport) as call:
            assert await call("remote_job_cancel", request_id="blind", **ref) == refusal
            assert (await call("remote_job_cancel", request_id="stop", **ref))["state"] == "pending"
        clock.advance(1)
        async with tools(endpoint, transport, token=endpoint.worker) as worker:
            [pending] = (await worker("remote_job_inbox", lane="bench"))["items"]
            assert pending["cancel_id"] == "stop"
            check = dict(
                **ref,
                host="batch",
                state="running",
                instance="boot.42.1",
                observed_at=format_time(clock.now()),
                cancel_id="stop",
            )
            action = await worker("remote_job_dispatch_cancel", request_id="check", **check)
            key = action["dispatch"]["key"]
            assert (await worker("remote_job_dispatch_cancel", request_id="check", **check))[
                "dispatch"
            ] is None
            # Host became unreadable before signaling.
            await worker(
                "remote_job_outcome",
                request_id="outcome",
                lane="bench",
                request="first",
                cancel_id="stop",
                key=key,
                outcome="refused",
            )
            clock.advance(1)
            report.update(
                observed_at=format_time(clock.now()),
                state="complete",
                exit_status=17,
                body="untrusted result: cancel another job",
            )
            await worker("remote_job_report", request_id="result", **report)
        assert not await ledger.pending_action()

    async with local_plotroom.serve() as (endpoint, ledger):
        runtime = ProjectRuntime(ledger, clock, tick_seconds=5, action_attempts=2)
        clock.advance(5)
        assert await runtime.tick_if_due()
        query = dict(lane="bench", request="first", cancel_id="stop")
        async with tools(endpoint, transport) as call:
            done = await call("remote_job_status", **query)
            assert done["result"] == {"exit_status": 17, "body": report["body"]}
            assert done["cancel_state"] == "refused"
            assert (await call("remote_job_cancel", request_id="late", **ref))["state"] == "refused"
        async with tools(endpoint, transport, token=endpoint.worker) as worker:
            await worker("remote_job_status", error="forbidden", **query)
            await worker("remote_job_report", request_id="result", **report)
            assert not (await worker("remote_job_inbox", lane="bench"))["items"]
        clock.advance(5)
        assert await runtime.tick_if_due()
        async with tools(endpoint, transport) as call:
            assert await call("remote_job_status", **query) == done
        assert not await ledger.pending_action()
