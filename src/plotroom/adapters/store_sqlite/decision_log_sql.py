"""Separate metadata-only rows for the project's external decisions and asks."""

from dataclasses import asdict
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

from plotroom.core.decision_log import DecisionLogRef, ReferenceKind

_INSERT = text("""
    INSERT INTO decision_log_refs
      (id, kind, entry_id, locator, recorded_by, created_at, posted_at, option_count, settled_by)
    VALUES
      (:id, :kind, :entry_id, :locator, :recorded_by, :created_at,
       :posted_at, :option_count, :settled_by)
""")
_LIST = text("""
    SELECT ref.* FROM decision_log_refs AS ref
    WHERE ref.kind = :kind AND (NOT :stale_only OR EXISTS (
        SELECT 1 FROM next_items AS item
        WHERE item.subject_ref = ref.id AND item.kind = 'ask_stale' AND item.state != 'closed'
    ))
    ORDER BY ref.created_at, ref.id
""")
_PENDING = text("""
    SELECT * FROM decision_log_refs WHERE kind = 'ask' AND settled_by IS NULL ORDER BY id
""")
_FIND = text("SELECT * FROM decision_log_refs WHERE kind = 'ask' AND id = :id")
_SETTLE = text("""
    UPDATE decision_log_refs SET settled_by = :decision_id
    WHERE id = :id AND kind = 'ask' AND settled_by IS NULL
""")


def reference_from_row(row: Row[Any]) -> DecisionLogRef:
    return DecisionLogRef(
        row.id,
        row.kind,
        row.entry_id,
        row.locator,
        row.recorded_by,
        row.created_at,
        row.posted_at,
        row.option_count,
        row.settled_by,
    )


async def insert_reference(connection: AsyncConnection, ref: DecisionLogRef) -> None:
    await connection.execute(_INSERT, asdict(ref))


async def list_references(
    connection: AsyncConnection, kind: ReferenceKind, stale_only: bool = False
) -> list[DecisionLogRef]:
    rows = await connection.execute(_LIST, {"kind": kind, "stale_only": stale_only})
    return [reference_from_row(row) for row in rows]


async def pending_reference_asks(connection: AsyncConnection) -> list[DecisionLogRef]:
    return [reference_from_row(row) for row in await connection.execute(_PENDING)]


async def find_reference_ask(connection: AsyncConnection, ask_id: str) -> DecisionLogRef | None:
    row = (await connection.execute(_FIND, {"id": ask_id})).first()
    return None if row is None else reference_from_row(row)


async def settle_reference_ask(connection: AsyncConnection, ask_id: str, decision_id: str) -> None:
    await connection.execute(_SETTLE, {"id": ask_id, "decision_id": decision_id})
