"""History seeks and transaction-local advancement of the pending ask streams."""

import json
from dataclasses import replace
from typing import Any

from sqlalchemy import Row, TextClause, text
from sqlalchemy.ext.asyncio import AsyncConnection

from plotroom.core.history import HISTORY_LIMIT, PENDING_LIMIT, HistoryWindow

_POSITION = text("SELECT value FROM project_meta WHERE key = :key")
_ADVANCE = text("""
    INSERT INTO project_meta (key, value) VALUES (:key, :value)
    ON CONFLICT (key) DO UPDATE SET value = excluded.value
""")
_WRAP = text("DELETE FROM project_meta WHERE key = :key")


# Bound filter work even when no candidate matches. Both arms seek on their
# chronological indexes. Only two keys cross the SQLite boundary.
_DECISION_KEYS = text("""
    SELECT created_at, id FROM decisions WHERE (created_at,id) > (:stamp,:id)
    ORDER BY created_at,id LIMIT 2 OFFSET :skip
""")
_ASK_KEYS = text("""
    SELECT created_at, id FROM human_asks WHERE (created_at,id) > (:stamp,:id)
    UNION ALL
    SELECT created_at, id FROM decision_log_refs
    WHERE kind='ask' AND (created_at,id) > (:stamp,:id)
    ORDER BY created_at,id LIMIT 2 OFFSET :skip
""")


async def bound_filter(
    connection: AsyncConnection, window: HistoryWindow, *, asks: bool
) -> HistoryWindow:
    if window.limit is None:
        return window
    keys = (
        await connection.execute(
            _ASK_KEYS if asks else _DECISION_KEYS,
            {"stamp": window.created_at, "id": window.id, "skip": HISTORY_LIMIT - 1},
        )
    ).all()
    if len(keys) < 2:
        return window
    return replace(window, through=(keys[0].created_at, keys[0].id))


def seek(window: HistoryWindow) -> dict[str, Any]:
    end, last = window.through or ("~", "")
    return {
        "stamp": window.created_at,
        "id": window.id,
        "end": end,
        "last": last,
        "limit": window.limit + 1 if window.limit is not None else -1,
    }


async def pending_page(
    connection: AsyncConnection,
    key: str,
    highest: TextClause,
    pending: TextClause,
    **params: str,
) -> list[Row[Any]]:
    """Freeze an upper ID at round start so later inserts cannot prevent wrapping."""

    async def read(after: str, until: str) -> list[Row[Any]]:
        result = await connection.execute(
            pending, {**params, "after": after, "until": until, "limit": PENDING_LIMIT}
        )
        return list(result)

    saved = await connection.scalar(_POSITION, {"key": key})
    until = ""
    rows: list[Row[Any]] = []
    if saved is not None:
        after, until = json.loads(saved)
        rows = await read(after, until)
    if not rows:
        # A settlement can remove the entire tail. Start the next round now.
        until = await connection.scalar(highest, params)
        if until is not None:
            rows = await read("", until)
    if len(rows) == PENDING_LIMIT and rows[-1].id < until:
        await connection.execute(_ADVANCE, {"key": key, "value": json.dumps([rows[-1].id, until])})
    elif saved is not None:
        await connection.execute(_WRAP, {"key": key})
    return rows
