"""Bounded mixed histories and durable rotation of pending asks."""

import json
import os
import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Row, event
from sqlalchemy.ext.asyncio import AsyncConnection

from fakes import FixedClock
from plotroom.adapters.store_sqlite import asks_sql, decision_log_sql
from plotroom.core.ask_checks import ASK_STALE, Ask
from plotroom.core.decision_log import DecisionLogRef
from plotroom.core.envelope import ok
from plotroom.core.events import LedgerError, NewEvent, format_time
from plotroom.core.history import HistoryWindow
from test_decision_log import URL, opened
from test_human_queue import ORCHESTRATOR, REPO, decision_args, open_checks


def report(request: pytest.FixtureRequest, name: str, metrics: dict[str, Any]) -> None:
    payload = json.dumps(metrics)
    request.node.user_properties.append((name, payload))
    print(metrics)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as output:
            output.write(f"- {name} `{payload}`\n")


def seed(path: Path, clock: FixedClock, size: int, start: int = 0) -> None:
    """Equal timestamps across and within sources, reverse insertion and sparse matches."""
    now = clock.now()
    old = format_time(now - timedelta(days=8))
    with closing(sqlite3.connect(path)) as db, db:
        for n in reversed(range(start, start + size)):
            stamp = format_time(now + timedelta(seconds=n // 3))
            posted = old if n >= start + size - 2 else format_time(now)
            suffix = f"{n:06}"
            db.execute(
                """INSERT INTO decisions VALUES (?, 'human', 'copy', '{"kind":"chat","ref":"turn"}',
                   ?, '[]', ?)""",
                ("dec_" + suffix, '["#42"]' if n % 4 == 3 else '["#420"]', stamp),
            )
            db.execute(
                """INSERT INTO human_asks VALUES (?, ?, ?, 'copy', '["A"]', ?, ?, ?, NULL)""",
                ("ask_" + suffix, REPO, n + 1, n + 1, posted, stamp),
            )
            for kind, prefix in (("ask", "ask_ref_"), ("decision", "dec_ref_")):
                db.execute(
                    """INSERT INTO decision_log_refs VALUES (?, ?, 'same', 'log/same',
                    'orchestrator', ?, ?, NULL, NULL)""",
                    (prefix + suffix, kind, stamp, posted if kind == "ask" else None),
                )


@pytest.mark.parametrize("size", [100, 203])
async def test_bounded_mixed_pages(
    tmp_path: Path, size: int, request: pytest.FixtureRequest
) -> None:
    clock = FixedClock()
    async with opened(tmp_path, URL, clock=clock) as (store, ledger):
        seed(store.path, clock, size)
        # The old list-only helpers cannot return a continuation. Never silently truncate.
        with pytest.raises(LedgerError, match="decision_page"):
            await ledger.list_decisions(ORCHESTRATOR, None)
        with pytest.raises(LedgerError, match="ask_page"):
            await ledger.list_asks(ORCHESTRATOR, False)
        metrics: dict[str, Any] = {"rows_per_source": size}
        for key, prefix, field in (("decisions", "dec", "decision_id"), ("asks", "ask", "ask_id")):
            seen: list[str] = []
            sizes: list[int] = []
            after = None
            while True:
                page = (
                    await ledger.decision_page("observer", None, after=after)
                    if key == "decisions"
                    else await ledger.ask_page("observer", False, after=after)
                )
                assert 0 < len(page[key]) <= 50
                sizes.append(len(json.dumps(ok(page), indent=2).encode()))
                seen.extend(row[field] for row in page[key])
                assert len(seen) <= size * 2
                if "next_after" not in page:
                    break
                assert len(page[key]) == 50
                after = page["next_after"]
            expected = sorted(
                (n // 3, f"{source}_{n:06}")
                for n in range(size)
                for source in (prefix, prefix + "_ref")
            )
            assert seen == [row_id for _, row_id in expected]
            assert max(sizes) < 25000
            metrics[key + "_page_bytes"] = sizes

        after = None
        matched: list[str] = []
        while True:
            page = await ledger.decision_page(ORCHESTRATOR, "#42", limit=7, after=after)
            matched.extend(row["decision_id"] for row in page["decisions"])
            assert len(page["decisions"]) <= 7
            assert len(matched) <= size // 4
            if "next_after" not in page:
                break
            assert page["next_after"] > (after or "")
            after = page["next_after"]
        assert matched == [f"dec_{n:06}" for n in range(3, size, 4)]
        report(request, "history", metrics)


@pytest.mark.parametrize("size", [100, 203])
async def test_bounded_pending_rounds(
    tmp_path: Path, size: int, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    clock = FixedClock()
    copies: list[str] = []
    refs: list[str] = []
    copy_row = asks_sql.ask_from_row
    ref_row = decision_log_sql.reference_from_row

    def copy_count(row: Row[Any]) -> Ask:
        copies.append(row.id)
        return copy_row(row)

    def reference_count(row: Row[Any]) -> DecisionLogRef:
        refs.append(row.id)
        return ref_row(row)

    monkeypatch.setattr(asks_sql, "ask_from_row", copy_count)
    monkeypatch.setattr(decision_log_sql, "reference_from_row", reference_count)
    passes: list[tuple[int, int]] = []
    tick = NewEvent("core", "core.tick", "first")
    async with opened(tmp_path, URL, clock=clock, github=True) as (store, ledger):
        seed(store.path, clock, size)
        assert await ledger.pending_ask_issues(REPO) == set(range(1, size + 1))
        await ledger.append("system", tick)
        assert not (await ledger.append("system", tick)).created
        passes.append((len(copies), len(refs)))
        assert passes == [(50, 50)]
        assert not await open_checks(ledger)
        seed(store.path, clock, 50, start=size)
    async with opened(tmp_path, URL, clock=clock, github=True) as (store, ledger):
        for n in range(50, size, 50):
            await ledger.append("system", NewEvent("core", "core.tick", f"tick-{n}"))
            passes.append((len(copies) - n, len(refs) - n))
            count = min(50, size - n)
            assert passes[-1] == (count, count)
        assert copies == [f"ask_{n:06}" for n in range(size)]
        assert refs == [f"ask_ref_{n:06}" for n in range(size)]
        checks = await open_checks(ledger)
        assert set(checks) == {(ASK_STALE, key) for key in copies[-2:] + refs[-2:]}
        await ledger.append("system", NewEvent("core", "core.tick", "wrapped"))
        assert copies[size:] == copies[:50]
        assert refs[size:] == refs[:50]
        for n in range(50, size + 50, 50):
            await ledger.append("system", NewEvent("core", "core.tick", f"again-{n}"))
        assert copies[size:] == [f"ask_{n:06}" for n in range(size + 50)]
        assert refs[size:] == [f"ask_ref_{n:06}" for n in range(size + 50)]
        expected = set(checks) | {(ASK_STALE, key) for key in copies[-2:] + refs[-2:]}
        final = await open_checks(ledger)
        assert set(final) == expected
        assert final.items() >= checks.items()
        with closing(sqlite3.connect(store.path)) as db:
            assert db.execute(
                "SELECT count(*) FROM next_items WHERE kind = 'ask_stale'"
            ).fetchone() == (8,)
        metrics = {"rows_per_source": size, "pending_rows": passes}
        report(request, "pending", metrics)


async def test_pending_progress_is_atomic_and_independent(tmp_path: Path) -> None:
    async with opened(tmp_path, URL) as (store, _):
        seed(store.path, FixedClock(), 52)
        async with store.transaction() as tx:
            first = await tx.unsettled_asks(REPO)
            links = await tx.pending_reference_asks()
        async with store.transaction() as tx:
            assert not await tx.unsettled_asks("foreign/repo")

        async def abort() -> None:
            async with store.transaction() as tx:
                assert len(await tx.unsettled_asks(REPO)) == 2
                assert len(await tx.pending_reference_asks()) == 2
                raise RuntimeError("abort")

        with pytest.raises(RuntimeError, match="abort"):
            await abort()
        async with store.transaction() as tx:
            assert [a.ask_id for a in await tx.unsettled_asks(REPO)] == ["ask_000050", "ask_000051"]
        async with store.transaction() as tx:
            assert await tx.unsettled_asks(REPO) == first
            assert len(await tx.pending_reference_asks()) == 2
        async with store.transaction() as tx:
            assert await tx.pending_reference_asks() == links


async def test_stale_pages_preserve_snoozed_and_exclude_settled(tmp_path: Path) -> None:
    clock = FixedClock()
    async with opened(tmp_path, URL, github=True, clock=clock) as (store, ledger):
        seed(store.path, clock, 8)
        await ledger.append("system", NewEvent("core", "core.tick", "tick"))
        items = await open_checks(ledger)
        await ledger.execute(
            ORCHESTRATOR, "ack", "snooze", {"item": items[ASK_STALE, "ask_000006"]}
        )
        args = decision_args(
            where_ref={"kind": "chat", "ref": "same"}, settles=["ask_000007", "ask_ref_000006"]
        )
        await ledger.execute(ORCHESTRATOR, "decide", "settle", args)
        page = await ledger.ask_page(ORCHESTRATOR, True, limit=1)
        assert [r["ask_id"] for r in page["asks"]] == ["ask_000006"]
        last = await ledger.ask_page(ORCHESTRATOR, True, limit=1, after=page["next_after"])
        assert [r["ask_id"] for r in last["asks"]] == ["ask_ref_000007"]
        assert "next_after" not in last
        with closing(sqlite3.connect(store.path)) as db:
            assert not db.execute("SELECT key FROM project_meta WHERE key LIKE 'asks.%'").fetchall()


async def test_continuation_permissions_and_validation(tmp_path: Path) -> None:
    async with (
        opened(tmp_path, URL) as (store, ledger),
        opened(tmp_path, None, project="other") as (_, other),
    ):
        seed(store.path, FixedClock(), 4)
        first = await ledger.decision_page("observer", None, limit=1)
        token = first["next_after"]
        assert await other.decision_page("observer", None, after=token) == {"decisions": []}
        for after in (token, "bad"):
            with pytest.raises(LedgerError, match="orchestrator"):
                await ledger.decision_page("worker:w", None, after=after)
        for invalid in (token, "bad", "2026-02-31T00:00:00.000000Z|ask_1", "bad|ask_1", "x" * 1000):
            with pytest.raises(LedgerError) as rejected:
                await ledger.ask_page(ORCHESTRATOR, False, after=invalid)
            assert rejected.value.code == "invalid"
        for limit in (0, -1, 51, True):
            with pytest.raises(LedgerError) as rejected:
                await ledger.ask_page(ORCHESTRATOR, False, limit=limit)
            assert rejected.value.code == "invalid"
        await ledger.execute(
            ORCHESTRATOR, "ask", "new", {"reference": {"entry_id": "now", "option_count": 0}}
        )
        assert len(await open_checks(ledger)) == 1


async def test_history_and_pending_sql_seek_and_limit_before_materializing(tmp_path: Path) -> None:
    async with opened(tmp_path, URL) as (store, ledger):
        seed(store.path, FixedClock(), 100)
        reads: list[tuple[str, tuple[object, ...]]] = []

        def capture(
            _connection: object,
            _cursor: object,
            sql: str,
            parameters: tuple[object, ...],
            _context: object,
            _executemany: bool,
        ) -> None:
            if sql.strip().startswith("SELECT") and "project_meta" not in sql:
                reads.append((sql, parameters))

        engine = store._engine.sync_engine  # pyright: ignore[reportPrivateUsage]
        event.listen(engine, "after_cursor_execute", capture)
        try:
            decisions = await ledger.decision_page("observer", "#42", limit=3)
            await ledger.decision_page("observer", "#42", limit=3, after=decisions["next_after"])
            asks = await ledger.ask_page("observer", False, limit=3)
            await ledger.ask_page("observer", True, limit=3, after=asks["next_after"])
            async with store.transaction() as tx:
                await tx.unsettled_asks(REPO)
                await tx.pending_reference_asks()
        finally:
            event.remove(engine, "after_cursor_execute", capture)

        # Re-execute the captured statements against the unchanged history fixture.
        expected = [
            ("ix_decisions_created", 2),
            ("ix_decisions_created", 4),
            ("ix_decisions_created", 2),
            ("ix_decisions_created", 4),
            ("ix_human_asks_created", 4),
            ("ix_log_refs_created", 4),
            ("ix_human_asks_created", 2),
            ("ix_human_asks_created", 0),
            ("ix_log_refs_created", 0),
            ("ix_pending_human_asks", 1),
            ("ix_pending_human_asks", 50),
            ("ix_pending_log_asks", 1),
            ("ix_pending_log_asks", 50),
        ]
        with closing(sqlite3.connect(store.path)) as db:
            for (sql, params), (index, count) in zip(reads, expected, strict=True):
                plan = " ".join(r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql, params))
                assert index in plan, plan
                assert "TEMP B-TREE" not in plan, plan
                assert len(db.execute(sql, params).fetchall()) == count


async def test_settled_tail_wraps_on_the_next_tick(tmp_path: Path) -> None:
    clock = FixedClock()
    async with opened(tmp_path, URL, github=True, clock=clock) as (store, ledger):
        seed(store.path, clock, 51)
        await ledger.append("system", NewEvent("core", "core.tick", "start"))
        with closing(sqlite3.connect(store.path)) as db, db:
            db.execute("UPDATE human_asks SET settled_by='dec_000000' WHERE id='ask_000050'")
            db.execute(
                "UPDATE decision_log_refs SET settled_by='dec_000000' WHERE id='ask_ref_000050'"
            )
        clock.advance(8 * 86400)
        await ledger.append("system", NewEvent("core", "core.tick", "wrap"))
        assert set(await open_checks(ledger)) == {
            (ASK_STALE, f"{prefix}_{n:06}") for prefix in ("ask", "ask_ref") for n in range(50)
        }


async def test_page_cannot_split_a_settlement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with opened(tmp_path, URL) as (store, ledger):
        seed(store.path, FixedClock(), 1)
        read_copies = asks_sql.list_asks
        args = decision_args(
            where_ref={"kind": "chat", "ref": "same"}, settles=["ask_000000", "ask_ref_000000"]
        )

        async def settle_between_reads(
            connection: AsyncConnection, stale_only: bool, window: HistoryWindow
        ) -> list[Ask]:
            copies = await read_copies(connection, stale_only, window)
            await ledger.execute(ORCHESTRATOR, "decide", "settle", args)
            return copies

        with monkeypatch.context() as patch:
            patch.setattr(asks_sql, "list_asks", settle_between_reads)
            before = await ledger.list_asks(ORCHESTRATOR, False)
        assert [row["settled_by"] for row in before] == [None, None]
        after = await ledger.list_asks(ORCHESTRATOR, False)
        assert after[0]["settled_by"] is not None
        assert after[0]["settled_by"] == after[1]["settled_by"]


async def test_default_copy_only_project_keeps_all_records_and_immediate_checks(
    tmp_path: Path,
) -> None:
    clock = FixedClock()
    async with opened(tmp_path, None, github=True, clock=clock) as (store, ledger):
        seed(store.path, clock, 51)
        with closing(sqlite3.connect(store.path)) as db, db:
            db.execute("DELETE FROM decision_log_refs")
        decisions = await ledger.decision_page(ORCHESTRATOR, None)
        assert [d["decision_id"] for d in decisions["decisions"]] == [
            f"dec_{n:06}" for n in reversed(range(51))
        ]
        assert "next_after" not in decisions
        assert len(await ledger.list_asks(ORCHESTRATOR, False)) == 51
        assert len((await ledger.ask_page(ORCHESTRATOR, False, limit=5))["asks"]) == 5
        await ledger.append("system", NewEvent("core", "core.tick", "tick"))
        assert set(await open_checks(ledger)) == {
            (ASK_STALE, "ask_000049"),
            (ASK_STALE, "ask_000050"),
        }


async def test_sparse_filters_advance_even_across_empty_pages(tmp_path: Path) -> None:
    async with opened(tmp_path, URL) as (store, ledger):
        seed(store.path, FixedClock(), 105)
        for kind in ("decisions", "asks"):
            after = None
            for _ in range(6):
                page = (
                    await ledger.decision_page(ORCHESTRATOR, "#absent", after=after)
                    if kind == "decisions"
                    else await ledger.ask_page(ORCHESTRATOR, True, after=after)
                )
                assert page[kind] == []
                if "next_after" not in page:
                    assert after is not None
                    break
                assert page["next_after"] > (after or "")
                after = page["next_after"]
            else:
                pytest.fail("sparse history failed to terminate")
