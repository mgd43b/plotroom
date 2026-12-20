"""Store decisions in the project's local SQLite database."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

from plotroom.adapters.store_sqlite.history_sql import seek
from plotroom.core.history import HistoryWindow
from plotroom.core.human_queue import Decision

_INSERT_DECISION = text("""
    INSERT INTO decisions (id, who, exact_words, where_ref, governs, settles, created_at)
    VALUES (:id, :who, :exact_words, :where_ref, :governs, :settles, :created_at)
""")
_FILTER = """
    SELECT * FROM decisions AS decision
    WHERE (decision.created_at, decision.id) > (:stamp, :id)
      AND (decision.created_at, decision.id) <= (:end, :last)
      AND (:governs IS NULL OR EXISTS (
        SELECT 1 FROM json_each(decision.governs) AS ticket WHERE ticket.value = :governs
    ))
"""
_LIST_DECISIONS = text(_FILTER + " ORDER BY decision.created_at, decision.id LIMIT :limit")
_LEGACY_DECISIONS = text(_FILTER + " ORDER BY decision.rowid")


async def insert_decision(connection: AsyncConnection, decision: Decision) -> None:
    await connection.execute(
        _INSERT_DECISION,
        {
            "id": decision.decision_id,
            "who": decision.who,
            "exact_words": decision.exact_words,
            "where_ref": json.dumps(decision.where_ref),
            "governs": json.dumps(decision.governs),
            "settles": json.dumps(decision.settles),
            "created_at": decision.created_at,
        },
    )


async def list_decisions(
    connection: AsyncConnection, governs: str | None, window: HistoryWindow
) -> list[Decision]:
    rows = await connection.execute(
        _LEGACY_DECISIONS if window.limit is None else _LIST_DECISIONS,
        {"governs": governs, **seek(window)},
    )
    return [decision_from_row(row) for row in rows]


def decision_from_row(row: Row[Any]) -> Decision:
    return Decision(
        row.id,
        row.who,
        row.exact_words,
        json.loads(row.where_ref),
        json.loads(row.governs),
        json.loads(row.settles),
        row.created_at,
    )


async def decision_refs(connection: AsyncConnection) -> list[tuple[str, list[str]]]:
    rows = await connection.execute(text("SELECT id, governs FROM decisions"))
    return [(row.id, json.loads(row.governs)) for row in rows]
