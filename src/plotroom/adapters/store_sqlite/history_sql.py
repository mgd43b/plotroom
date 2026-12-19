"""History seeks and transaction-local advancement of the pending ask streams."""

import json
from typing import Any

from sqlalchemy import Row, TextClause, text
from sqlalchemy.ext.asyncio import AsyncConnection

from plotroom.core.history import PENDING_LIMIT, HistoryWindow

_POSITION = text("SELECT value FROM project_meta WHERE key = :key")
_ADVANCE = text("""
    INSERT INTO project_meta (key, value) VALUES (:key, :value)
    ON CONFLICT (key) DO UPDATE SET value = excluded.value
""")
_WRAP = text("DELETE FROM project_meta WHERE key = :key")


def seek(window: HistoryWindow) -> dict[str, Any]:
    return {"stamp": window.created_at, "id": window.id, "limit": window.limit + 1}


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
