"""Exclusive history positions shared by the two local sources for each list."""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from plotroom.core.decision_log import ReferenceKind
from plotroom.core.events import LedgerError

HISTORY_LIMIT = 50
PENDING_LIMIT = 50
_POSITION = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{6})?Z)"
    r"\|((?:dec|ask)_[A-Za-z0-9_-]{1,64})"
)


@dataclass(frozen=True)
class HistoryBatch[T]:
    """Matches and the last key examined if a sparse filter exhausted its scan."""

    rows: list[T]
    through: tuple[str, str] | None = None

    def __len__(self) -> int:
        return len(self.rows)


@dataclass(frozen=True)
class HistoryWindow:
    created_at: str = ""
    id: str = ""
    limit: int | None = HISTORY_LIMIT
    through: tuple[str, str] | None = None

    @classmethod
    def parse(
        cls, kind: ReferenceKind, limit: int | None, after: object, *, enabled: bool
    ) -> HistoryWindow:
        if limit is None:
            if not enabled and after is None:
                return cls(limit=None)
            limit = HISTORY_LIMIT
        if type(limit) is not int or not 1 <= limit <= HISTORY_LIMIT:
            raise LedgerError("invalid", f"limit must be an integer from 1 to {HISTORY_LIMIT}")
        if after is None:
            return cls(limit=limit)
        match = _POSITION.fullmatch(after) if isinstance(after, str) else None
        prefix = "dec_" if kind == "decision" else "ask_"
        if match and match[2].startswith(prefix):
            try:
                datetime.fromisoformat(match[1])
            except ValueError:
                pass
            else:
                return cls(match[1], match[2], limit)
        raise LedgerError("invalid", "invalid history continuation")

    def page(
        self, kind: ReferenceKind, rows: list[dict[str, Any]], through: tuple[str, str] | None
    ) -> dict[str, Any]:
        """Merge at most one page plus one lookahead from each source."""
        if self.limit is None:
            return {f"{kind}s": rows}
        field = f"{kind}_id"
        rows.sort(key=lambda row: (row["created_at"], row[field]))
        result: dict[str, Any] = {f"{kind}s": rows[: self.limit]}
        if len(rows) > self.limit:
            last = rows[self.limit - 1]
            through = last["created_at"], last[field]
        if through is not None:
            result["next_after"] = "|".join(through)
        return result


FIRST_WINDOW = HistoryWindow()
