"""Project writer storage for explicit mappings, worker reports and verified branch reads."""

import json
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from plotroom.core.claim_activity import BranchActivity, BranchObservation, ItemActivity
from plotroom.core.claim_release import ClaimEvidence
from plotroom.core.events import format_time
from plotroom.core.quiet_window import ClaimLink


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


async def evidence(connection: AsyncConnection, repository: str | None = None) -> ClaimEvidence:
    state = ClaimEvidence({}, {}, {})
    for row in await connection.execute(text("SELECT * FROM claim_links")):
        paths = state.links.setdefault(row.lane, {})
        link = ClaimLink(row.item, row.branch, datetime.fromisoformat(row.linked_at))
        paths[row.glob] = (*paths.get(row.glob, ()), link)
    for row in await connection.execute(
        text(
            "SELECT a.* FROM item_activity a JOIN lanes l ON l.id=a.lane WHERE l.state!='archived'"
        )
    ):
        state.items.setdefault(row.lane, {})[row.item] = ItemActivity(
            row.repository,
            row.lane,
            row.worker,
            row.item,
            row.last_seq,
            _time(row.heartbeat_at),
            _time(row.message_at),
            bool(row.unpushed),
        )
    for row in await connection.execute(
        text(
            "SELECT * FROM branch_activity WHERE repository=:repository "
            "AND branch IN (SELECT branch FROM claim_links)"
        ),
        {"repository": repository},
    ):
        read = BranchObservation(
            row.repository,
            row.branch,
            datetime.fromisoformat(row.as_of),
            row.head_sha,
            tuple(json.loads(row.open_pulls)) if row.open_pulls is not None else None,
        )
        state.branches[row.branch] = BranchActivity(read, _time(row.quiet_since))
    return state


async def link_claims(
    connection: AsyncConnection, lane: str, globs: list[str], link: ClaimLink
) -> None:
    await connection.execute(
        text(
            "INSERT INTO claim_links (lane, glob, item, branch, linked_at) "
            "VALUES (:lane, :glob, :item, :branch, :at) ON CONFLICT DO NOTHING"
        ),
        [
            {
                "lane": lane,
                "glob": path,
                "item": link.item,
                "branch": link.branch,
                "at": format_time(link.linked_at),
            }
            for path in globs
        ],
    )


async def save_item(connection: AsyncConnection, item: ItemActivity) -> None:
    await connection.execute(
        text(
            "INSERT INTO item_activity "
            "(lane, item, repository, worker, last_seq, heartbeat_at, message_at, unpushed) "
            "VALUES (:lane, :item, :repo, :worker, :seq, :heartbeat, :message, :unpushed) "
            "ON CONFLICT(lane, item) DO UPDATE SET last_seq=excluded.last_seq, "
            "heartbeat_at=excluded.heartbeat_at, message_at=excluded.message_at, "
            "unpushed=excluded.unpushed"
        ),
        {
            "lane": item.lane,
            "item": item.item,
            "repo": item.repository,
            "worker": item.worker,
            "seq": item.last_seq,
            "heartbeat": format_time(item.heartbeat_at) if item.heartbeat_at else None,
            "message": format_time(item.message_at) if item.message_at else None,
            "unpushed": item.unpushed,
        },
    )


async def save_branch(connection: AsyncConnection, activity: BranchActivity) -> None:
    read = activity.latest
    assert read is not None
    await connection.execute(
        text(
            "INSERT INTO branch_activity "
            "(repository, branch, as_of, head_sha, open_pulls, quiet_since) "
            "VALUES (:repo, :branch, :at, :sha, :pulls, :since) "
            "ON CONFLICT(repository, branch) DO UPDATE SET as_of=excluded.as_of, "
            "head_sha=excluded.head_sha, open_pulls=excluded.open_pulls, "
            "quiet_since=excluded.quiet_since"
        ),
        {
            "repo": read.repository,
            "branch": read.branch,
            "at": format_time(read.as_of),
            "sha": read.head_sha,
            "pulls": json.dumps(read.open_pulls) if read.open_pulls is not None else None,
            "since": format_time(activity.quiet_since) if activity.quiet_since else None,
        },
    )
