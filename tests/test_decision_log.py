"""Project-bound ledger, replay and search contracts for external references."""

import sqlite3
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Any

import pytest

from fakes import FixedClock
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.core.ask_checks import ASK_OPTIONLESS, ASK_STALE
from plotroom.core.catalog import build_catalog
from plotroom.core.events import LedgerError, NewEvent, format_time
from plotroom.core.ledger import Ledger
from plotroom.core.search import backfill_search
from test_human_queue import (
    HUMAN,
    ORCHESTRATOR,
    REPO,
    WORDS,
    ask_args,
    decision_args,
    issue_states,
    observe_comment,
    open_checks,
)
from test_search_sources import indexed_rows

URL = "https://example.org/privatefolder/{entry_id}"
REF = {"reference": {"entry_id": "pointer123"}}


@asynccontextmanager
async def opened(
    directory: Path,
    pattern: str | None,
    *,
    project: str = "demo",
    clock: FixedClock | None = None,
    github: bool = False,
) -> AsyncGenerator[tuple[SqliteStore, Ledger]]:
    store = SqliteStore(project, directory)
    repo = REPO if github else None
    catalog = build_catalog(github_repository=repo, human_login=HUMAN, decision_log=pattern)
    ledger = Ledger(
        store,
        catalog,
        clock or FixedClock(),
        github_repository=repo,
        human_login=HUMAN,
        search=store,
    )
    try:
        await store.migrate()
        ledger.start()
        yield store, ledger
    finally:
        await ledger.stop()
        await store.close()


@pytest.mark.parametrize("command", ["ask", "decide"])
async def test_write_reopen_and_replay_are_bound_to_original_project(
    tmp_path: Path, command: str
) -> None:
    path = tmp_path / "missing" / "{entry_id}.md"
    async with (
        opened(tmp_path, str(path)) as (_, first),
        opened(tmp_path, URL, project="other") as (_, second),
    ):
        record = (await first.execute(ORCHESTRATOR, command, "same", REF)).result
        other = (await second.execute(ORCHESTRATOR, command, "same", REF)).result
        assert record["locator"] == str(path.with_name("pointer123.md"))
        assert other["locator"] == "https://example.org/privatefolder/pointer123"
        assert not path.parent.exists()
        [event] = [
            event for event in await first.events_after(0) if event.kind == f"core.{command}"
        ]
        assert event.fields["args"] == REF
        assert event.body == ""
        assert event.fields["result"] == record
        assert record["created_at"] == event.observed_at
        assert record["mode"] == "reference"
        assert record["verified"] is False
        assert record["recorded_by"] == ORCHESTRATOR

    async with opened(tmp_path, None) as (_, disabled):
        with pytest.raises(LedgerError) as refusal:
            await disabled.execute(ORCHESTRATOR, command, "same", REF)
        assert "pointer123" not in str(refusal.value)
        rows = (
            await disabled.list_asks(ORCHESTRATOR, False)
            if command == "ask"
            else await disabled.list_decisions(ORCHESTRATOR, None)
        )
        assert rows == [record]

    async with opened(tmp_path, URL) as (_, reopened):
        head = await reopened.head_seq()
        replay = await reopened.execute(ORCHESTRATOR, command, "same", REF)
        assert replay.replayed
        assert replay.result == record
        for args in (
            {"reference": {"entry_id": "changed"}},
            ask_args() if command == "ask" else decision_args(),
        ):
            with pytest.raises(LedgerError):
                await reopened.execute(ORCHESTRATOR, command, "same", args)
        assert await reopened.head_seq() == head
        for role in (ORCHESTRATOR, "observer"):
            rows = (
                await reopened.list_asks(role, False)
                if command == "ask"
                else await reopened.list_decisions(role, None)
            )
            assert rows == [record]
        assert (await reopened.execute(ORCHESTRATOR, command, "fresh", REF)).result[
            "locator"
        ] == other["locator"]


@pytest.mark.parametrize("command", ["ask", "decide"])
async def test_rejections_are_atomic_and_do_not_return_locators(
    tmp_path: Path, command: str
) -> None:
    async with opened(tmp_path, None) as (_, disabled):
        with pytest.raises(LedgerError):
            await disabled.execute(ORCHESTRATOR, command, "disabled", REF)
        assert await disabled.head_seq() == 0
    async with opened(tmp_path, URL) as (store, ledger):
        invalid: list[dict[str, Any]] = [
            {"project": "foreign", **REF},
            {"reference": {"entry_id": "a", "project": "foreign"}},
            {"reference": {"entry_id": "a", "locator": "https://other.example/a"}},
            {"reference": {"entry_id": "a", "body": "invented words"}},
            {"reference": {"entry_id": "../bad"}},
            {"reference": {"entry_id": "a", "option_count": 0 if command == "decide" else True}},
            {**REF, **(ask_args() if command == "ask" else decision_args())},
        ]
        for args in invalid:
            with pytest.raises(LedgerError) as refused:
                await ledger.execute(ORCHESTRATOR, command, "invalid", args)
            assert "privatefolder" not in str(refused.value)
        for role in ("worker:fixture", "observer"):
            with pytest.raises(LedgerError) as refused:
                await ledger.execute(role, command, "invalid", REF)
            assert refused.value.code == "forbidden"
            assert "privatefolder" not in str(refused.value)
        assert await ledger.head_seq() == 0
        assert await ledger.list_asks(ORCHESTRATOR, False) == []
        assert await ledger.list_decisions(ORCHESTRATOR, None) == []
        assert indexed_rows(store.path) == {}


async def test_pending_ask_ticks_and_private_backfill_without_github(tmp_path: Path) -> None:
    clock = FixedClock()
    args = {
        "reference": {
            "entry_id": "pointer123",
            "posted_at": format_time(clock.now()),
            "option_count": 0,
        }
    }
    async with opened(tmp_path, URL, clock=clock) as (store, ledger):
        ask = (await ledger.execute(ORCHESTRATOR, "ask", "posted", args)).result
        with pytest.raises(LedgerError):
            await ledger.execute(
                ORCHESTRATOR,
                "ask",
                "posted",
                {"reference": {**args["reference"], "option_count": False}},
            )
        unknown = (await ledger.execute(ORCHESTRATOR, "ask", "missing", REF)).result
        assert unknown["missing"] == ["posted_at", "option_count"]
        decision = (await ledger.execute(ORCHESTRATOR, "decide", "pointer", REF)).result
        assert set(await open_checks(ledger)) == {(ASK_OPTIONLESS, ask["ask_id"])}
        clock.advance(7 * 86400 + 1)
        await ledger.append("system", NewEvent("core", "core.tick", "tick"))
        pending = await open_checks(ledger)
        assert set(pending) == {(kind, ask["ask_id"]) for kind in (ASK_OPTIONLESS, ASK_STALE)}
        assert await ledger.list_asks(ORCHESTRATOR, True) == [ask]
        expected = {("ask", row["ask_id"]) for row in (ask, unknown)} | {
            ("decision", decision["decision_id"])
        }
        copy = await ledger.execute(
            ORCHESTRATOR, "decide", "copy", decision_args(where_ref={"kind": "chat", "ref": "turn"})
        )
        bodies = dict.fromkeys(expected, "pointer123")
        bodies["decision", copy.result["decision_id"]] = WORDS
        assert {key: body for key, (_, body) in indexed_rows(store.path).items()} == bodies
        with closing(sqlite3.connect(store.path)) as db, db:
            assert db.execute("SELECT count(*) FROM human_asks").fetchone() == (0,)
            assert db.execute("SELECT exact_words FROM decisions").fetchall() == [(WORDS,)]
            # Simulate an unindexed ledger while preserving the actual pending records.
            db.execute("DELETE FROM message_fts")
            db.execute("DELETE FROM search_records")
        await backfill_search(ledger, store, limit=1)
        assert {key: body for key, (_, body) in indexed_rows(store.path).items()} == bodies
        assert await open_checks(ledger) == pending
        assert await ledger.list_asks(ORCHESTRATOR, True) == [ask]
        assert (await ledger.search("privatefolder", None, 20, role=ORCHESTRATOR)).total == 0
        for role in ("worker:fixture", "drain", "clerk"):
            assert (await ledger.search("pointer123", None, 20, role=role)).total == 0
        for role in (ORCHESTRATOR, "observer"):
            page = await ledger.search("pointer123", None, 20, role=role)
            assert {(hit.kind, hit.id) for hit in page.hits} == expected


@pytest.mark.parametrize("pattern", [None, URL])
async def test_copies_preserve_author_words_search_settlement_and_retries(
    tmp_path: Path, pattern: str | None
) -> None:
    async with opened(tmp_path, pattern, github=True) as (_, ledger):
        await issue_states(ledger, {42: "open"})
        await observe_comment(ledger)
        ask = await ledger.execute(ORCHESTRATOR, "ask", "full", ask_args())
        assert (await ledger.execute(ORCHESTRATOR, "ask", "full", ask_args(issue=3))).replayed
        with pytest.raises(LedgerError):
            await ledger.execute(ORCHESTRATOR, "ask", "wrong", ask_args(text="changed"))
        with pytest.raises(LedgerError):
            await ledger.execute(
                ORCHESTRATOR,
                "decide",
                "wrong",
                decision_args(exact_words=WORDS.replace("\r\n", "\n")),
            )
        await observe_comment(ledger, comment_id=9002, author="other")
        with pytest.raises(LedgerError):
            await ledger.execute(
                ORCHESTRATOR,
                "decide",
                "wrong-author",
                decision_args(where_ref={**decision_args()["where_ref"], "comment_id": 9002}),
            )
        if pattern:
            with pytest.raises(LedgerError):
                await ledger.execute(ORCHESTRATOR, "ask", "full", REF)
            with pytest.raises(LedgerError):
                await ledger.execute(
                    ORCHESTRATOR, "decide", "mixed", {**REF, "settles": [ask.result["ask_id"]]}
                )
            await ledger.execute(ORCHESTRATOR, "decide", "link", REF)
            assert (await ledger.list_asks(ORCHESTRATOR, False))[0]["settled_by"] is None
        args = decision_args(settles=[ask.result["ask_id"]])
        dec = await ledger.execute(ORCHESTRATOR, "decide", "full", args)
        assert (await ledger.execute(ORCHESTRATOR, "decide", "full", args)).replayed
        [record] = await ledger.list_asks(ORCHESTRATOR, False)
        assert record["text"] == WORDS
        assert record["options"] == ask_args()["options"]
        assert record["settled_by"] == dec.result["decision_id"]
        [decision] = await ledger.list_decisions(ORCHESTRATOR, "7.1")
        assert decision["exact_words"] == WORDS
        page = await ledger.search("Café", ("decision", "ask"), 20, role="observer")
        assert {hit.id for hit in page.hits} == {dec.result["decision_id"], ask.result["ask_id"]}
