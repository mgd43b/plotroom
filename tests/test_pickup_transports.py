"""Opt-in pickup calls over authenticated MCP transports."""

import asyncio
import json
from dataclasses import replace
from itertools import count
from pathlib import Path
from typing import Any

import pytest

from conftest import write_config
from fakes import FixedClock
from patience import start_daemon, stop_daemon
from plotroom.app.config import ConfigError, load_config
from plotroom.app.serve import Daemon
from plotroom.app.tokens import TokenRegistry
from test_transport_contract import Endpoint, Request, connection, message


@pytest.mark.parametrize(
    "settings",
    [
        "",
        "deadline_seconds = 0",
        "deadline_seconds = true",
        "deadline_seconds = 1\nretries = -1",
        "deadline_seconds = 10\nheartbeat_seconds = 0",
        "deadline_seconds = 10\nretry_seconds = 0",
        "deadline_seconds = 10\nretries = 101",
    ],
)
def test_invalid_pickup_policy(tmp_path: Path, settings: str) -> None:
    config = write_config(tmp_path)
    config.write_text(config.read_text() + "\n[projects.demo.pickup]\n" + settings)
    with pytest.raises(ConfigError, match="pickup"):
        load_config(config, {})


@pytest.mark.parametrize("transport", ["http", "stdio"])
@pytest.mark.usefixtures("token_home")
async def test_pickup_tools_on_both_transports(tmp_path: Path, transport: str) -> None:
    config = write_config(tmp_path)
    config.write_text(
        config.read_text()
        + """
[projects.demo.workers.alice]
[projects.demo.pickup]
deadline_seconds = 30
retry_seconds = 5
retries = 2
heartbeat_seconds = 60
"""
    )
    options = load_config(config, {})
    registry = TokenRegistry(options.data_dir)
    orch = registry.issue("demo", "orchestrator", local=True)
    worker = registry.issue("demo", "worker:alice", local=True)
    clock = FixedClock()
    daemon = Daemon(options, clock=clock)
    serving, port = await start_daemon(daemon)
    try:
        endpoint = Endpoint(
            f"http://127.0.0.1:{port}/mcp", config, orch, orch, worker, asyncio.Queue()
        )
        ids = count(2)

        async def call(
            send: Request, name: str, *, deny: bool = False, **args: Any
        ) -> dict[str, Any]:
            number = next(ids)
            if name != "next":
                args["request_id"] = str(number)
            response = await send(
                message("modern", number, "tools/call", name=name, arguments=args)
            )
            result = json.loads(response["result"]["content"][0]["text"])
            assert result["ok"] is not deny, result
            return result.get("data", {})

        async with connection(endpoint, transport, "modern") as send:
            await call(
                send, "lane_start", lane="a", worker="alice", branch="alice", work_items=["#1"]
            )
            urgent = await call(send, "urgent_send", lane="a", text="review", item="#1")
            await call(send, "pickup", lane="a", message=urgent["message"], deny=True)
        async with connection(replace(endpoint, token=worker), transport, "modern") as send:
            await call(send, "urgent_send", lane="a", text="wrong role", deny=True)
            receipt = await call(send, "pickup", lane="a", message=urgent["message"])
            assert receipt["miss_item"] is None
            await call(send, "worker_status", lane="a", status="safety_stop")
        async with connection(endpoint, transport, "modern") as send:
            [stop] = (await call(send, "next", kind="worker_stopped"))["items"]
            assert stop["context"]["reason"] == "safety_stop"
            await call(send, "worker_status", lane="a", status="recovered")
            assert not (await call(send, "next", kind="worker_stopped"))["items"]
    finally:
        await stop_daemon(daemon, serving)
