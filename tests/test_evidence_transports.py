"""The evidence commands use the configured project, source and authenticated worker."""

import json
import shutil
from pathlib import Path

import pytest

from conftest import write_config
from plotroom.app.config import ConfigError, load_config
from test_epic3_e2e import LocalPlotroom, tools
from test_epic3_e2e import local_plotroom as local_plotroom
from test_evidence import TEST, block


@pytest.mark.parametrize(
    "settings",
    [
        "order = [1]",
        'order = ["r1", "r1"]',
        'order = [""]',
        'order = ["r1"]\nsources.local = "a"',
        'sources.prod = "a"',
        'sources = "a"',
        'ordering = ["r1"]',
    ],
)
def test_invalid_configuration(tmp_path: Path, settings: str) -> None:
    config = write_config(tmp_path)
    config.write_text(config.read_text() + "\n[projects.demo.evidence]\n" + settings)
    with pytest.raises(ConfigError, match="evidence"):
        load_config(config, {})


def source(root: Path) -> Path:
    script = Path("_bmad/method/scripts/tickets.py")
    trusted = root / "trusted" / script
    trusted.parent.mkdir(parents=True)
    shutil.copyfile(script, trusted)
    tree = root / "mirror/epic-example"
    (tree.parent / "_bmad").mkdir(parents=True)
    (tree / "tickets").mkdir(parents=True)
    (tree / "epic-example.md").write_text("---\ntype: epic\n---\n")
    ticket = tree / "tickets/tickets.toml"
    definition = block((TEST,)).replace("#17", "17")
    ticket.write_text(
        '[[entry]]\nid = 17\ntype = "story"\ntitle = "Example"\n'
        f"description = {json.dumps(definition)}\n"
    )
    return ticket


@pytest.mark.parametrize("transport", ["http", "stdio"])
async def test_evidence_tools(local_plotroom: LocalPlotroom, transport: str) -> None:
    config = local_plotroom.config
    ticket = source(config.parent)
    original = ticket.read_bytes()
    config.write_text(
        config.read_text().replace(
            "[projects.demo]",
            '[projects.demo]\nticket_tree = "mirror/epic-example"\nbmad_installation = "trusted"',
        )
        + """
[projects.demo.evidence]
order = ["v9", "v10"]
sources.test = "bench"
[projects.demo.routes]
timing = "bench"
"""
    )
    async with local_plotroom.serve() as (endpoint, _):
        async with tools(endpoint, transport) as call:
            await call(
                "lane_start",
                request_id="start",
                lane="bench",
                worker="relay",
                branch="topic",
                work_items=["17"],
            )
            tracked = await call("evidence_sync", request_id="sync", work_item="17")
            assert tracked["state"] == "needs_evidence"
            await call(
                "evidence_release",
                request_id="no",
                project="demo",
                lane="bench",
                environment="test",
                release="v9",
                succeeded=True,
                error="forbidden",
            )
        async with tools(endpoint, transport, token=endpoint.worker) as worker:
            await worker("evidence_sync", request_id="no", work_item="17", error="forbidden")
            await worker("evidence_status", work_item="17", error="forbidden")
            args = dict(project="demo", lane="bench", environment="test", release="v9")
            observed = await worker(
                "evidence_release", request_id="release", succeeded=True, **args
            )
            assert observed["advanced"]
            [request] = (await worker("next", kind="evidence_request"))["items"]
            assert request["context"]["work_item"] == "17"
            receipt = {
                **args,
                "work_item": "17",
                "kind": "measure",
                "version": 1,
                "sequence": 1,
                "passed": True,
                "reference": "logs/sample",
            }
            await worker(
                "evidence_receipt",
                request_id="foreign",
                error="forbidden",
                **{**receipt, "project": "other"},
            )
            await worker("evidence_receipt", request_id="proof", **receipt)
            assert not (await worker("next", kind="evidence_request"))["items"]
            await worker(
                "evidence_receipt",
                request_id="proof",
                error="conflict",
                **{**receipt, "sequence": 2},
            )
        async with tools(endpoint, transport) as call:
            assert (await call("evidence_status", work_item="17"))["state"] == "passed"
        assert ticket.read_bytes() == original
    async with local_plotroom.serve() as (endpoint, _), tools(endpoint, transport) as call:
        assert (await call("evidence_status", work_item="17"))["state"] == "passed"
        ticket.write_text("invalid")
        assert await call("evidence_sync", request_id="sync", work_item="17") == tracked
        await call("evidence_sync", request_id="new", work_item="17", error="unavailable")
