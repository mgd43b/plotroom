"""Pin a small github.com project's behavior before enabling a quiet window."""

from pathlib import Path

import pytest

from fakes import FixedClock
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.app.config import load_config
from plotroom.app.runtime import ProjectRuntime
from plotroom.core.catalog import build_catalog
from plotroom.core.claims import CLAIM_OVERLAP
from plotroom.core.events import LedgerError
from plotroom.core.ledger import Ledger
from plotroom.core.work_items import IDLE_WORKER
from plotroom.ports.work_items import WorkItem


class ReadyWork:
    async def ready_items(self) -> tuple[WorkItem, ...]:
        return tuple(WorkItem(key, key) for key in ("#1", "#2", "#3"))

    async def body(self, ref: str) -> str | None:
        return None


async def test_no_setting_preserves_claims_overlaps_assignments_and_idle_work(
    tmp_path: Path,
) -> None:
    settings = tmp_path / "plotroom.toml"
    settings.write_text(
        """
data_dir = "data"
[projects.demo.github]
repository = "fixture/repo"
[projects.demo.workers.a]
[projects.demo.workers.b]
[projects.demo.workers.idle]
""",
        encoding="utf-8",
    )
    config = load_config(settings, {})
    github = config.github["demo"]
    assert github.api_url == "https://api.github.com"
    assert github.claim_quiet_seconds is None
    workers = config.workers["demo"]
    clock = FixedClock()
    config.data_dir.mkdir()
    store = SqliteStore("demo", config.data_dir)
    await store.migrate()
    ledger = Ledger(
        store,
        build_catalog(workers, github_repository=github.repository),
        clock,
        github_repository=github.repository,
    )
    ledger.start()
    runtime = ProjectRuntime(
        ledger,
        clock,
        tick_seconds=config.tick_seconds,
        action_attempts=2,
        workers=workers,
        work_items=ReadyWork(),
    )
    role = "orchestrator"
    try:
        clock.advance(config.tick_seconds)
        assert await runtime.tick_if_due()
        for name, ref in (("a", "#1"), ("b", "#2")):
            await ledger.execute(
                role,
                "lane_start",
                name,
                {"lane": name, "branch": name, "worker": name, "work_items": [ref]},
            )
            await ledger.execute(
                role,
                "claim",
                name,
                {"lane": name, "globs": ["src/**"], "reason": "editing"},
            )
        before = (await ledger.read_board(role))[1]
        claims = (await ledger.read_claims(role, None, 0, 10))[1]
        assert [(claim.lane, claim.glob) for claim in claims] == [("a", "src/**"), ("b", "src/**")]
        assert [item.kind for item in before] == [CLAIM_OVERLAP, IDLE_WORKER]
        assert before[1].context == {"worker": "idle", "work_items": ["#3"]}
        for days in (1, 30):
            clock.advance(days * 86400)
            assert await runtime.tick_if_due()
            assert (await ledger.read_board(role))[1] == before
            assert (await ledger.read_claims(role, None, 0, 10))[1] == claims
            with pytest.raises(LedgerError, match="already assigned"):
                await ledger.execute(
                    role,
                    "lane_start",
                    f"retry-{days}",
                    {
                        "lane": "new",
                        "branch": "other",
                        "worker": "idle",
                        "work_items": ["fixture/repo#1"],
                    },
                )
    finally:
        await ledger.stop()
        await store.close()
