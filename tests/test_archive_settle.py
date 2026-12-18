"""Archiving obsolete post-merge work preserves what actually happened."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.exc import IntegrityError

from fakes import FixedClock
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.core.budgets import Budget
from plotroom.core.checklists import ARCHIVE_PROPOSAL, CHECKLIST_REMINDER, propose_lane_archive
from plotroom.core.events import LedgerError
from plotroom.core.ledger import Ledger
from plotroom.core.merge_notices import LANE_MERGE_UNROUTED, LANE_MERGED
from plotroom.core.unit_of_work import UnitOfWork
from test_checklist_lifecycle import (
    DESTINATION,
    LANE,
    SHA,
    STEPS,
    lane_snapshot,
    prepare,
    start_destination,
)
from test_lane_merge_notice import (
    MERGE_SHA,
    observed,
    poll,
    start_lanes,
)
from test_lane_merge_notice import (
    open_ledger as controller_ledger,
)
from test_trigger_actions import open_ledger, pull, runtime

ROLE = "orchestrator"
SETTLE = "lane_archive_settle"
REASON = "Superseded by the new rollout"
ARGS = {"lane": LANE, "reason": REASON}


def contents(directory: Path) -> list[str]:
    with closing(sqlite3.connect(directory / "demo.db")) as db:
        return list(db.iterdump())


async def move(ledger: Ledger, source: str, destination: str, step_id: int) -> str:
    result = await ledger.execute(
        ROLE,
        "checklist_move",
        f"{source}-{step_id}",
        {"lane": source, "destination": destination, "step_id": step_id},
    )
    return result.result["follow_up_id"]


async def prepare_merged_lanes(ledger: Ledger, steps: list[dict[str, str]]) -> None:
    await prepare(ledger, steps)
    await start_destination(ledger)
    await pull(ledger, 1)
    await pull(ledger, 2, state="open")
    await ledger.execute(
        "worker:relay",
        "lane_ready",
        "second",
        {"lane": DESTINATION, "pr": 2, "head_sha": SHA, "checklist": STEPS},
    )
    await pull(ledger, 2)


async def test_preview_settle_replay_and_history(tmp_path: Path) -> None:
    clock = FixedClock()
    third = {"step": "Report", "owner": ROLE, "ref": "report"}
    async with open_ledger(tmp_path, clock) as ledger:
        await prepare_merged_lanes(ledger, [*STEPS, third])
        await ledger.execute(
            "worker:desktop",
            "checklist_done",
            "done",
            {"lane": LANE, "step_id": 1, "ref": "settled:actually completed"},
        )
        outgoing = await move(ledger, LANE, DESTINATION, 2)
        incoming = await move(ledger, DESTINATION, LANE, 1)
        await ledger.execute(
            ROLE,
            "trigger",
            "watch",
            {
                "predicate": {"checklist_empty": {"lane": LANE}},
                "action": {"notify_orchestrator": {"text": "Finished"}},
            },
        )
        for lane in (LANE, DESTINATION):
            await ledger.execute(
                ROLE, "claim", lane, {"lane": lane, "globs": [f"{lane}/**"], "reason": "fixture"}
            )
        await ledger.run("system", lambda uow: propose_lane_archive(uow, LANE))
        runner = runtime(ledger, clock)
        clock.advance(86400)
        assert await runner.tick_if_due()
        _, reminders = await ledger.read_next(ROLE, 0, 50, kind=CHECKLIST_REMINDER)
        snoozed = next(item for item in reminders if item.context["lane"] == LANE)
        await ledger.execute(ROLE, "ack", "later", {"item": snoozed.id})
        before = contents(tmp_path)
        other = await lane_snapshot(ledger, DESTINATION)
        rows = await ledger.lane_archive_preview(ROLE, [LANE, "missing", DESTINATION])
        steps = [{"step_id": 3, **third}, {"follow_up_id": incoming, **STEPS[0]}]
        assert rows[0] == {"lane": LANE, "steps": steps}
        assert rows[1]["error"]["code"] == "not_found"
        assert rows[2]["steps"] == [
            {"step_id": 2, **STEPS[1]},
            {"follow_up_id": outgoing, **STEPS[1]},
        ]
        assert contents(tmp_path) == before
        with pytest.raises(LedgerError, match="open checklist"):
            await ledger.execute(ROLE, "lane_archive", "normal", {"lane": LANE})
        args = {**ARGS, "evidence": {incoming: "ticket/4"}}
        result = await ledger.execute(ROLE, SETTLE, "settle", args)
        assert result.result["state"] == "archived"
        decision = {"role": ROLE, "reason": REASON}
        assert result.result["settled"] == [
            {**steps[0], **decision},
            {**steps[1], **decision, "evidence": "ticket/4"},
        ]
        assert await lane_snapshot(ledger, DESTINATION) == other
        assert [claim.lane for claim in (await ledger.read_claims(ROLE, None, 0, 50))[1]] == [
            DESTINATION
        ]

        async def check_items(uow: UnitOfWork) -> None:
            assert await uow.active_item(ARCHIVE_PROPOSAL, LANE) is None
            active = await uow.active_items(CHECKLIST_REMINDER)
            assert {item.context["lane"] for item in active} == {DESTINATION}

        await ledger.run("system", check_items)
        events = await ledger.events_after(0, limit=250)
        [receipt] = [event for event in events if event.kind == "core.lane_archive_settle"]
        assert receipt.lane_id == LANE
        assert receipt.fields["result"] == result.result
        assert not {event.kind for event in events} & {"core.checklist_empty", "core.trigger_fired"}

    async with open_ledger(tmp_path, clock) as ledger:
        replay = await ledger.execute(ROLE, SETTLE, "settle", args)
        assert replay.replayed
        assert replay.result == result.result
        assert await ledger.events_after(0, limit=250) == events

        async def history(uow: UnitOfWork) -> None:
            checklist = await uow.find_checklist(LANE)
            assert checklist is not None
            assert not checklist.open_steps()
            assert not checklist.finished
            assert checklist.render()["steps"] == [
                {"id": 1, **STEPS[0], "completion_ref": "settled:actually completed"},
                {"id": 2, **STEPS[1], "completion_ref": f"follow_up:{outgoing}"},
                {"id": 3, **third, "completion_ref": None, "settlement": decision},
            ]
            [follow_up] = await uow.follow_up_steps(LANE)
            assert await uow.find_follow_up_step(LANE, incoming) == follow_up
            assert follow_up.render() == {
                "id": incoming,
                **STEPS[0],
                "completion_ref": None,
                "settlement": {**decision, "evidence": "ticket/4"},
            }

        await ledger.run("system", history)
        assert (await ledger.list_triggers(ROLE, None))[0]["state"] == "open"
        await refused(ledger, LANE, "conflict")


async def refused(ledger: Ledger, lane: str, code: str) -> None:
    [preview] = await ledger.lane_archive_preview(ROLE, [lane])
    assert preview["lane"] == lane
    assert preview["error"]["code"] == code
    with pytest.raises(LedgerError) as exc:
        await ledger.execute(ROLE, SETTLE, "refused", {**ARGS, "lane": lane})
    assert exc.value.code == code


async def test_bad_input_and_other_roles_leave_no_trace(tmp_path: Path) -> None:
    async with open_ledger(tmp_path, FixedClock()) as ledger:
        await prepare(ledger, STEPS)
        await pull(ledger, 1)
        await ledger.execute(ROLE, "checklist_done", "done", {"lane": LANE, "step_id": 1})
        before = contents(tmp_path)
        for role in ("observer", "worker:desktop", "clerk", "drain", "bridge", "system"):
            with pytest.raises(LedgerError) as exc:
                await ledger.lane_archive_preview(role, [LANE])
            assert exc.value.code == "forbidden"
            with pytest.raises(LedgerError) as exc:
                await ledger.execute(role, SETTLE, "denied", ARGS)
            assert exc.value.code == "forbidden"
        for lanes in ([], [" "]):
            with pytest.raises(LedgerError) as exc:
                await ledger.lane_archive_preview(ROLE, lanes)
            assert exc.value.code == "invalid"
        for args in (
            {"lane": LANE},
            {**ARGS, "reason": "  "},
            *(
                {**ARGS, "evidence": evidence}
                for evidence in (
                    {"2": "  "},
                    {"2": 1},
                    {"2": "valid", "1": "closed"},
                    {"3": "unknown"},
                    {"02": "alias"},
                )
            ),
        ):
            with pytest.raises(LedgerError) as exc:
                await ledger.execute(ROLE, SETTLE, "invalid", args)
            assert exc.value.code == "invalid"
        assert contents(tmp_path) == before


@pytest.mark.parametrize(
    ("evidence", "invalid"),
    [
        ({"1": "already done"}, '"1"'),
        ({"unknown": "missing", "2": "valid", "02": "alias"}, '"02", "unknown"'),
    ],
)
async def test_invalid_evidence_retry_after_restart(
    tmp_path: Path, evidence: dict[str, str], invalid: str
) -> None:
    clock = FixedClock()
    args = {**ARGS, "evidence": evidence}
    async with open_ledger(tmp_path, clock) as ledger:
        await prepare(ledger, STEPS)
        await pull(ledger, 1)
        await ledger.execute(ROLE, "checklist_done", "done", {"lane": LANE, "step_id": 1})
        before = contents(tmp_path)
        with pytest.raises(LedgerError) as first:
            await ledger.execute(ROLE, SETTLE, "retry", args)
        assert first.value.code == "invalid"
        assert first.value.message == f'Invalid evidence keys [{invalid}]. Open step IDs ["2"].'
        assert contents(tmp_path) == before

    async with open_ledger(tmp_path, clock) as ledger:
        with pytest.raises(LedgerError) as retry:
            await ledger.execute(ROLE, SETTLE, "retry", args)
        assert retry.value.code == first.value.code
        assert retry.value.message == first.value.message
        assert contents(tmp_path) == before


async def test_invalid_evidence_lists_follow_ups_by_id_after_checklist_steps(
    tmp_path: Path,
) -> None:
    clock = FixedClock()
    async with open_ledger(tmp_path, clock) as ledger:
        await prepare_merged_lanes(ledger, STEPS)
        with patch("plotroom.core.lanes.uuid") as ids:
            ids.uuid7.side_effect = ["z", "a"]
            await move(ledger, DESTINATION, LANE, 1)
            clock.advance(1)
            await move(ledger, DESTINATION, LANE, 2)
        args = {**ARGS, "evidence": {"follow_up_z": "valid", "3": "missing"}}
        with pytest.raises(LedgerError) as exc:
            await ledger.execute(ROLE, SETTLE, "mixed", args)
        assert exc.value.message == (
            'Invalid evidence keys ["3"]. Open step IDs ["1", "2", "follow_up_a", "follow_up_z"].'
        )


async def test_invalid_evidence_bounds_both_lists_and_escapes_keys(tmp_path: Path) -> None:
    steps = [{**STEPS[0], "step": str(i)} for i in range(12)]
    evidence = {f"bad-{i:02}": "ignored" for i in reversed(range(13))}
    evidence["\n" + "x" * 10000] = "ignored"
    async with open_ledger(tmp_path, FixedClock()) as ledger:
        await prepare(ledger, steps)
        await pull(ledger, 1)
        before = contents(tmp_path)
        with pytest.raises(LedgerError) as exc:
            await ledger.execute(ROLE, SETTLE, "many", {**ARGS, "evidence": evidence})
        assert exc.value.code == "invalid"
        assert exc.value.message == (
            'Invalid evidence keys ["\\n' + "x" * 63 + '"..., '
            '"bad-00", "bad-01", "bad-02", "bad-03", "bad-04", "bad-05", "bad-06", '
            '"bad-07", "bad-08"] (4 more). '
            'Open step IDs ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10"] (2 more).'
        )
        assert contents(tmp_path) == before


async def test_preview_bounds_the_batch_and_checks_each_lane_once(tmp_path: Path) -> None:
    from plotroom.core.lanes import settlement_candidates

    async with open_ledger(tmp_path, FixedClock()) as ledger:
        await prepare(ledger, STEPS)
        await pull(ledger, 1)
        with patch(
            "plotroom.core.ledger.settlement_candidates",
            new_callable=AsyncMock,
            wraps=settlement_candidates,
        ) as check:
            targets = [LANE, "missing"] * 100
            rows = await ledger.lane_archive_preview(ROLE, targets)
            assert [row["lane"] for row in rows] == targets
            assert check.await_count == 2


async def test_oversized_preview_is_invalid(tmp_path: Path) -> None:
    async with open_ledger(tmp_path, FixedClock()) as ledger:
        with pytest.raises(LedgerError, match="200") as exc:
            await ledger.lane_archive_preview(ROLE, [LANE] * 201)
        assert exc.value.code == "invalid"


async def test_eligibility_rechecked_in_writer(tmp_path: Path) -> None:
    async with open_ledger(tmp_path, FixedClock()) as ledger:
        await prepare(ledger, STEPS)
        await start_destination(ledger)
        await refused(ledger, "missing", "not_found")
        await refused(ledger, LANE, "conflict")
        await pull(ledger, 1)
        await move(ledger, LANE, DESTINATION, 1)
        await refused(ledger, DESTINATION, "conflict")
        assert (await ledger.lane_archive_preview(ROLE, [LANE]))[0]["steps"]
        args = {**ARGS, "evidence": {"1": "moved"}}
        with pytest.raises(LedgerError) as first:
            await ledger.execute(ROLE, SETTLE, "retry", args)
        assert first.value.code == "invalid"
        await poll(ledger, replace(observed("other", 4, "open"), branch="branch-1"))
        before = contents(tmp_path)
        with pytest.raises(LedgerError, match="open PR") as retry:
            await ledger.execute(ROLE, SETTLE, "retry", args)
        assert retry.value.code == "conflict"
        await refused(ledger, LANE, "conflict")
        assert contents(tmp_path) == before
        await ledger.execute(ROLE, "checklist_done", "last", {"lane": LANE, "step_id": 2})
        await poll(ledger, replace(observed("other", 4, "merged", MERGE_SHA), branch="branch-1"))
        await refused(ledger, LANE, "conflict")
        await ledger.execute(ROLE, "lane_archive", "empty", {"lane": LANE})


async def test_receipt_failure_rolls_back_cleanup(tmp_path: Path) -> None:
    async with open_ledger(tmp_path, FixedClock()) as ledger:
        await prepare(ledger, STEPS)
        await pull(ledger, 1)
        await ledger.run("system", lambda uow: propose_lane_archive(uow, LANE))
        with closing(sqlite3.connect(tmp_path / "demo.db")) as db:
            db.executescript("""
                CREATE TRIGGER fail_settlement BEFORE INSERT ON events
                WHEN NEW.kind = 'core.lane_archive_settle'
                BEGIN SELECT RAISE(ABORT, 'fixture failure'); END;
            """)
        before = contents(tmp_path)
        with pytest.raises(IntegrityError, match="fixture failure"):
            await ledger.execute(ROLE, SETTLE, "failed", ARGS)
        assert contents(tmp_path) == before
        with closing(sqlite3.connect(tmp_path / "demo.db")) as db:
            db.execute("DROP TRIGGER fail_settlement")
        result = await ledger.execute(ROLE, SETTLE, "failed", {**ARGS, "evidence": {"2": "report"}})
        assert result.result["settled"][1]["evidence"] == "report"


@pytest.mark.parametrize("delayed", [False, True])
async def test_live_merge_on_a_reused_branch_does_not_prove_a_new_lane_merged(
    tmp_path: Path,
    delayed: bool,
) -> None:
    async with controller_ledger(tmp_path, FixedClock()) as ledger:
        await start_lanes(ledger)
        await poll(ledger, observed("unrouted", 1, "open"), observed("claude", 2, "open"))
        await ledger.execute(
            "worker:claude",
            "lane_ready",
            "ready",
            {"lane": "lane-claude", "pr": 2, "head_sha": SHA, "checklist": STEPS},
        )
        await poll(ledger, observed("claude", 2, "merged", MERGE_SHA))
        merged = observed("unrouted", 1, "merged", MERGE_SHA)
        if not delayed:
            await poll(ledger, merged)
        await ledger.execute(ROLE, "lane_archive", "old", {"lane": "lane-unrouted"})
        await ledger.execute(
            ROLE,
            "lane_start",
            "new",
            {"lane": LANE, "worker": "unrouted", "branch": "b-unrouted", "work_items": []},
        )
        await move(ledger, "lane-claude", LANE, 1)
        if delayed:
            await poll(ledger, merged)
        await refused(ledger, LANE, "conflict")


@pytest.mark.parametrize(
    "evidence", ["opened", "reopened", "ready", "pushed", "backfilled", "invalidated", "dropped"]
)
async def test_follow_up_merge_without_controller_or_merge_sha(
    tmp_path: Path, evidence: str
) -> None:
    async with open_ledger(tmp_path, FixedClock()) as ledger:
        await prepare(ledger, STEPS)
        await pull(ledger, 1)
        destination = replace(observed("other", 2, "open"), branch="branch-2")
        if evidence in {"reopened", "ready", "pushed"}:
            await poll(ledger, destination)  # before the destination existed
        await start_destination(ledger)
        incoming = await move(ledger, LANE, DESTINATION, 1)
        if evidence in {"invalidated", "dropped"}:
            old = replace(observed("old", 3, "open"), branch="branch-2")
            await poll(ledger, old)
            await ledger.execute(
                "worker:relay",
                "lane_ready",
                "old",
                {
                    "lane": DESTINATION,
                    "pr": 3,
                    "head_sha": SHA,
                    "checklist": STEPS,
                },
            )
            await poll(
                ledger,
                replace(old, state="closed", head_sha="b" * 40 if evidence == "dropped" else SHA),
            )
        if evidence == "reopened":
            await poll(ledger, replace(destination, state="closed"))
        if evidence in {"ready", "pushed"}:
            await ledger.execute(
                "worker:relay",
                "lane_ready",
                "second",
                {"lane": DESTINATION, "pr": 2, "head_sha": SHA},
            )
        else:
            await poll(ledger, destination)
        if evidence == "pushed":
            destination = replace(destination, head_sha="c" * 40)
            await poll(ledger, destination)
        await poll(ledger, replace(destination, state="merged"))
        if evidence == "backfilled":
            # A first sighting of a different, already merged PR on this branch.
            await poll(ledger, replace(destination, number=4, state="merged"))
        if evidence == "dropped":
            before = contents(tmp_path)
            await refused(ledger, DESTINATION, "conflict")
            assert contents(tmp_path) == before
            return
        [row] = await ledger.lane_archive_preview(ROLE, [DESTINATION])
        assert row["steps"] == [{"follow_up_id": incoming, **STEPS[0]}]
        result = await ledger.execute(ROLE, SETTLE, "follow", {**ARGS, "lane": DESTINATION})
        assert result.result["settled"][0]["follow_up_id"] == incoming


@pytest.mark.parametrize("shared", [True, False])
async def test_follow_up_only_needs_live_lane_merge_and_retires_notices(
    tmp_path: Path, shared: bool
) -> None:
    clock = FixedClock()
    worker = "unrouted"
    lane = f"lane-{worker}"
    async with controller_ledger(tmp_path, clock) as ledger:
        await start_lanes(ledger)
        if shared:
            await ledger.execute(
                ROLE,
                "lane_start",
                "extra",
                {"lane": "extra", "branch": "other", "worker": worker, "work_items": []},
            )
        await poll(ledger, observed(worker, 3, "merged", MERGE_SHA), observed("claude", 1, "open"))
        await ledger.execute(
            "worker:claude",
            "lane_ready",
            "ready",
            {"lane": "lane-claude", "pr": 1, "head_sha": SHA, "checklist": STEPS},
        )
        await poll(ledger, observed("claude", 1, "merged", MERGE_SHA))
        incoming = await move(ledger, "lane-claude", lane, 1)
        await refused(ledger, lane, "conflict")  # a historical PR on this branch
        await poll(ledger, observed(worker, 2, "open"))
        await refused(ledger, lane, "conflict")
        await poll(ledger, observed(worker, 2, "merged", MERGE_SHA))
        kind = LANE_MERGED if shared else LANE_MERGE_UNROUTED
        assert await ledger.run("system", lambda uow: uow.active_items(kind))

        async def budget(uow: UnitOfWork) -> None:
            await uow.insert_budget(Budget("id", "run", lane, 1, "openrouter", "staging"))
            assert await uow.reserve_openrouter_key("fixture", "run")

        await ledger.run("system", budget)
        result = await ledger.execute(ROLE, SETTLE, "follow", {**ARGS, "lane": lane})
        assert result.result["settled"][0]["follow_up_id"] == incoming
        assert not await ledger.run("system", lambda uow: uow.active_items(kind))
    store = SqliteStore("demo", tmp_path)
    try:
        assert await store.read_openrouter_budgets(clock.now()) == [("run", 1, "fixture")]
        clock.advance(120)
        assert await store.read_openrouter_budgets(clock.now()) == []
    finally:
        await store.close()
