"""Exercise real transactions, clock ticks, replays and recovery on a temporary ledger."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from fakes import FixedClock
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.core.catalog import build_catalog
from plotroom.core.claim_activity import BranchObservation
from plotroom.core.claim_release import RELEASE_PROPOSAL, ClaimPolicy
from plotroom.core.events import LedgerError, NewEvent, format_time
from plotroom.core.intake import SESSION_MESSAGE
from plotroom.core.ledger import Ledger
from plotroom.core.work_items import IDLE_WORKER
from plotroom.ports.session_reader import SessionEvent
from plotroom.ports.work_items import WorkItem
from test_claim_activity import REPO, SHA, WINDOW

WORKERS = frozenset({"alice", "bob", "carol"})
OWNER = "worker:alice"
ORCH = "orchestrator"
POLICY = ClaimPolicy(REPO, WINDOW, WINDOW)
CONFIRM = {"lane": "one", "globs": ["src/a"]}


@asynccontextmanager
async def opened(path: Path, clock: FixedClock, *, enabled: bool = True) -> AsyncGenerator[Ledger]:
    store = SqliteStore("demo", path)
    await store.migrate()
    ledger = Ledger(
        store,
        build_catalog(WORKERS, github_repository=REPO),
        clock,
        github_repository=REPO,
        claim_policy=POLICY if enabled else None,
    )
    ledger.start()
    try:
        await ledger.initialize_overlaps()
        yield ledger
    finally:
        await ledger.stop()
        await store.close()


async def start(ledger: Ledger, worker: str, *refs: str) -> None:
    await ledger.execute(
        ORCH,
        "lane_start",
        worker,
        {
            "lane": "one" if worker == "alice" else worker,
            "worker": worker,
            "work_items": list(refs),
            "branch": worker,
        },
    )


async def seed(ledger: Ledger, clock: FixedClock) -> None:
    await start(ledger, "alice", "#1", "#2")
    ready = tuple(WorkItem(key, key) for key in ("ORG/demo#01", "#2", "#3"))
    await ledger.run("system", lambda uow: uow.replace_work_items(ready))
    for index, path in enumerate(("src/a", "src/b"), 1):
        await ledger.execute(
            OWNER,
            "claim",
            path,
            {
                "lane": "one",
                "globs": [path],
                "reason": "editing",
                "item": f"#{index}",
            },
        )
    await observe(ledger, clock)


async def observe(ledger: Ledger, clock: FixedClock, sha: str = SHA) -> None:
    await ledger.observe_claims([BranchObservation(REPO, "alice", clock.now(), sha, ())])


async def tick(ledger: Ledger, clock: FixedClock) -> dict[str, str]:
    await ledger.append("system", NewEvent("core", "core.tick", format_time(clock.now())))
    return {
        item.context["work_items"][0]: item.id
        for item in (await ledger.read_board(ORCH))[1]
        if item.kind == RELEASE_PROPOSAL.name
    }


async def status(ledger: Ledger, request: str, **fields: Any) -> None:
    await ledger.execute(
        OWNER,
        "lane_update",
        request,
        {
            "lane": "one",
            "waiting_on": "",
            "item": "#1",
            **fields,
        },
    )


@pytest.mark.parametrize("kind", ["message", "heartbeat"])
async def test_typed_activity_replay_across_restart(tmp_path: Path, kind: str) -> None:
    clock = FixedClock()

    async def report(ledger: Ledger) -> None:
        if kind == "heartbeat":
            await status(ledger, "heartbeat")
        else:
            await ledger.ingest(
                OWNER, SessionEvent(SESSION_MESSAGE, "s", "#2", "upstream"), item="org/demo#1"
            )

    async with opened(tmp_path, clock) as ledger:
        await seed(ledger, clock)
        clock.advance(30)
        await report(ledger)
        await ledger.ingest(OWNER, SessionEvent(SESSION_MESSAGE, "s", "working on #2", "body"))
        clock.advance(30)
        await observe(ledger, clock)
        first = await tick(ledger, clock)
        assert set(first) == {"#2"}
    async with opened(tmp_path, clock) as ledger:
        await report(ledger)
        clock.advance(30)
        await observe(ledger, clock)
        now = await tick(ledger, clock)
        assert set(now) == {"#1", "#2"}
        assert now["#2"] == first["#2"]


async def test_veto_blocks_direct_release_archive_and_start_after_restart(tmp_path: Path) -> None:
    clock = FixedClock()
    async with opened(tmp_path, clock) as ledger:
        await seed(ledger, clock)
        await status(ledger, "dirty", unpushed=True)
    async with opened(tmp_path, clock) as ledger:
        assert ledger.claim_branches == {"alice"}
        clock.advance(60)
        await observe(ledger, clock)
        assert set(await tick(ledger, clock)) == {"#2"}
        with pytest.raises(LedgerError, match="unpushed"):
            await ledger.execute(ORCH, "release", "drop", CONFIRM)
        with pytest.raises(LedgerError, match="unpushed"):
            await ledger.execute(ORCH, "lane_archive", "archive", {"lane": "one"})
        with pytest.raises(LedgerError, match="worker"):
            await ledger.execute(
                ORCH,
                "lane_update",
                "clear",
                {"lane": "one", "waiting_on": "", "item": "#1", "unpushed": False},
            )
        released = await ledger.execute(
            OWNER, "release", "partial", {"lane": "one", "globs": ["src/b", "not-claimed"]}
        )
        assert [path["glob"] for path in released.result["claims"]] == ["src/b"]
        assert ledger.claim_branches == {"alice"}
        await status(ledger, "clean", unpushed=False)
        await ledger.execute(OWNER, "release", "drop", CONFIRM)
        assert not ledger.claim_branches
        with pytest.raises(LedgerError, match="already assigned"):
            await start(ledger, "bob", "ORG/demo#01")


async def test_live_read_rechecks_in_writer_and_replays_audit(tmp_path: Path) -> None:
    clock = FixedClock()
    entered, resume = asyncio.Event(), asyncio.Event()

    async def read(branches: list[str]) -> list[BranchObservation]:
        assert branches == ["alice"]
        entered.set()
        await resume.wait()
        return [BranchObservation(REPO, "alice", clock.now(), SHA, ())]

    async with opened(tmp_path, clock) as ledger:
        await seed(ledger, clock)
        clock.advance(60)
        await observe(ledger, clock)
        first = (await tick(ledger, clock))["#1"]
        ledger.read_claim_branches = read
        args = {**CONFIRM, "proposal": first}
        with pytest.raises(LedgerError, match="own"):
            await ledger.execute("worker:bob", "release", "cross", args)
        assert not entered.is_set()
        async with asyncio.timeout(5):
            pending = asyncio.create_task(ledger.execute(ORCH, "release", "race", args))
            await entered.wait()
            await status(ledger, "active", waiting_on="orchestrator")
            for worker in ("bob", "carol"):
                with pytest.raises(LedgerError, match="assigned"):
                    await start(ledger, worker, "#1")
            resume.set()
            with pytest.raises(LedgerError, match="proposal"):
                await pending
        clock.advance(60)
        await observe(ledger, clock)
        second = (await tick(ledger, clock))["#1"]
        assert second != first
        args["proposal"] = second
        receipt = await ledger.execute(OWNER, "release", "yes", args)
        assert receipt.result["actor"] == OWNER
        assert receipt.result["worker_evidence"]["#1"]["heartbeat_at"]
        board = (await ledger.read_board(ORCH))[1]
        [waiting] = [item for item in board if item.kind == "lane_waiting"]
        assert waiting.context["work_items"] == ["#2"]
        assert {
            item.subject_ref: item.context["work_items"]
            for item in board
            if item.kind == IDLE_WORKER
        } == {"bob": ["ORG/demo#01", "#3"], "carol": ["ORG/demo#01", "#3"]}
    async with opened(tmp_path, clock) as ledger:
        replay = await ledger.execute(OWNER, "release", "yes", args)
        assert replay.replayed
        assert replay.result == receipt.result
        await start(ledger, "bob", "#1")
        with pytest.raises(LedgerError, match="assigned"):
            await start(ledger, "carol", "org/demo#1")


async def test_disabling_window_does_not_clear_veto_or_prevent_worker_clear(tmp_path: Path) -> None:
    clock = FixedClock()
    async with opened(tmp_path, clock) as ledger:
        await seed(ledger, clock)
        await status(ledger, "dirty", unpushed=True)
    async with opened(tmp_path, clock, enabled=False) as ledger:
        with pytest.raises(LedgerError, match="unpushed"):
            await ledger.execute(OWNER, "release", "premature", CONFIRM)
        with pytest.raises(LedgerError, match="unpushed"):
            await ledger.execute(ORCH, "lane_archive", "archive", {"lane": "one"})
        await status(ledger, "clear", unpushed=False)
        await ledger.execute(OWNER, "release", "clean", CONFIRM)
        await status(ledger, "heartbeat")
        clock.advance(3600)
        assert not await tick(ledger, clock)
        state = await ledger.run("system", lambda uow: uow.activity.claim_evidence())
        assert state.items["one"]["#1"].heartbeat_at is not None
        assert not state.items["one"]["#1"].unpushed


async def test_projection_open_then_closed_between_branch_polls_resets_window(
    tmp_path: Path,
) -> None:
    from plotroom.core.github import PULL_REQUESTS, ObservedPull, apply_pull_poll

    clock = FixedClock()
    async with opened(tmp_path, clock) as ledger:
        await seed(ledger, clock)
        clock.advance(60)
        await observe(ledger, clock)
        assert await tick(ledger, clock)
        for opened_now in (True, False):
            clock.advance(1)
            at = format_time(clock.now())
            pr = ObservedPull(1, "alice", SHA, REPO, "open" if opened_now else "closed", at, "")
            cursor = await ledger.fetch_cursor(REPO, PULL_REQUESTS)
            await ledger.run(
                "system",
                lambda uow, pull=pr, stamp=at, before=cursor: apply_pull_poll(
                    uow, REPO, before, (pull,), stamp
                ),
            )
        clock.advance(1)
        await observe(ledger, clock)
        assert not await tick(ledger, clock)


async def test_fresh_api_movement_invalidates_confirmation_across_restart(tmp_path: Path) -> None:
    clock = FixedClock()
    async with opened(tmp_path, clock) as ledger:
        await seed(ledger, clock)
        clock.advance(60)
        await observe(ledger, clock)
        proposal = (await tick(ledger, clock))["#1"]
    async with opened(tmp_path, clock) as ledger:

        async def changed(branches: list[str]) -> list[BranchObservation]:
            return [BranchObservation(REPO, "alice", clock.now(), "e" * 40, ())]

        ledger.read_claim_branches = changed
        clock.advance(1)
        with pytest.raises(LedgerError, match="proposal"):
            await ledger.execute(ORCH, "release", "live", {**CONFIRM, "proposal": proposal})
        assert not await tick(ledger, clock)
        with pytest.raises(LedgerError, match="assigned"):
            await start(ledger, "bob", "#1")


async def test_completion_reconciles_next_and_a_new_owner_cannot_be_displaced(
    tmp_path: Path,
) -> None:
    from plotroom.core.checklists import Checklist, ChecklistStep

    clock = FixedClock()
    async with opened(tmp_path, clock) as ledger:
        await seed(ledger, clock)
        steps = (ChecklistStep("verify", "alice", "receipt"),)
        checklist = Checklist("one", 1, REPO, "alice", 1, SHA, "active", steps)
        await ledger.run("system", lambda uow: uow.save_checklist(checklist))
        await ledger.execute(OWNER, "release", "path", CONFIRM)
        with pytest.raises(LedgerError, match="assigned"):
            await start(ledger, "bob", "#1")
        await ledger.execute(OWNER, "checklist_done", "done", {"lane": "one", "step_id": 1})
        board = (await ledger.read_board(ORCH))[1]
        offers = [item.context["work_items"] for item in board if item.kind == IDLE_WORKER]
        assert offers == [["ORG/demo#01", "#3"]] * 2
        await start(ledger, "bob", "#1")
        with pytest.raises(LedgerError, match="assigned"):
            await start(ledger, "carol", "#2")
        with pytest.raises(LedgerError) as error:
            await ledger.execute(OWNER, "claim", "reclaim", {**CONFIRM, "reason": "old assignment"})
        assert error.value.code == "conflict"
        await ledger.execute(
            "worker:bob",
            "lane_update",
            "dirty",
            {
                "lane": "bob",
                "item": "#1",
                "waiting_on": "",
                "unpushed": True,
            },
        )


async def test_branch_observations_do_not_cross_repository_changes(tmp_path: Path) -> None:
    clock = FixedClock()
    async with opened(tmp_path, clock) as ledger:
        await seed(ledger, clock)
    new_repo = "another/project"
    store = SqliteStore("demo", tmp_path)
    ledger = Ledger(
        store,
        build_catalog(WORKERS, github_repository=new_repo),
        clock,
        github_repository=new_repo,
        claim_policy=ClaimPolicy(new_repo, WINDOW, WINDOW),
    )
    ledger.start()
    try:
        clock.advance(60)
        await ledger.observe_claims([BranchObservation(new_repo, "alice", clock.now(), SHA, ())])
        assert not await tick(ledger, clock)
    finally:
        await ledger.stop()
        await store.close()
