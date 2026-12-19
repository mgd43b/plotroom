"""Train reads and transitions on the project writer's current connection."""

import json
from collections.abc import Callable, Mapping
from dataclasses import replace

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from plotroom.core.actions import Action
from plotroom.core.outbox import OutboxMessage
from plotroom.core.train_holds import HOLD_PREFIX
from plotroom.core.trains import Train, TrainLimits, TrainMember, TrainPins, TrainResult


class SqliteTrains:
    def __init__(self, live: Callable[[], AsyncConnection]) -> None:
        self._live = live

    async def staged_holds(self, now: str) -> tuple[OutboxMessage, ...]:
        rows = await self._live().execute(
            text("""
                SELECT action_key, worker, session_id, message, seq FROM claude_outbox
                WHERE done=0 AND action_key GLOB :pattern
                  AND (expires_at IS NULL OR expires_at<=:now) ORDER BY seq
            """),
            {"pattern": f"{HOLD_PREFIX}*", "now": now},
        )
        return tuple(
            OutboxMessage(row.action_key, row.worker, row.session_id, row.message, row.seq)
            for row in rows
        )

    async def hold_action(self, key: str) -> Action | None:
        rows = await self._live().execute(
            text("SELECT * FROM actions WHERE action_key=:key"), {"key": key}
        )
        row = rows.first()
        if row is None:
            return None
        return Action(key, row.kind, row.cause_id, json.loads(row.payload), row.attempts, row.state)

    async def _read(self, repo: str, sha: str | None) -> tuple[Train, ...]:
        rows = await self._live().execute(
            text("""
                SELECT t.*,m.pr,m.head_sha FROM trains t JOIN train_members m ON m.train_id=t.id
                WHERE t.repository=:repo AND (t.candidate_sha=:sha
                  OR (:sha IS NULL AND t.state IN ('pending','passed')))
                ORDER BY t.id,m.position
            """),
            {"repo": repo, "sha": sha},
        )
        trains: dict[int, Train] = {}
        members: dict[int, list[TrainMember]] = {}
        for row in rows:
            if row.id not in trains:
                pins = TrainPins(row.base_sha, row.candidate_sha, (), row.predecessor)
                result = (
                    TrainResult(row.result_id, bool(row.passed), row.failed_pr)
                    if row.result_id is not None
                    else None
                )
                trains[row.id] = Train(
                    row.id,
                    row.branch,
                    pins,
                    row.depth,
                    TrainLimits(row.max_size, row.max_depth),
                    row.state,
                    result,
                )
                members[row.id] = []
            members[row.id].append(TrainMember(row.pr, row.head_sha))
        return tuple(
            replace(t, pins=replace(t.pins, members=tuple(members[t.id]))) for t in trains.values()
        )

    async def get(self, repo: str, sha: str) -> Train | None:
        rows = await self._read(repo, sha)
        return rows[0] if rows else None

    async def active(self, repo: str) -> tuple[Train, ...]:
        return await self._read(repo, None)

    async def result_owner(self, repo: str, result_id: str) -> str | None:
        return await self._live().scalar(
            text("SELECT candidate_sha FROM trains WHERE repository=:repo AND result_id=:result"),
            {"repo": repo, "result": result_id},
        )

    async def tracked(self, repo: str, pr: int) -> bool:
        disposition = await self._live().scalar(
            text("""
                SELECT m.disposition FROM train_members m JOIN trains t ON t.id=m.train_id
                WHERE t.repository=:repo AND m.pr=:pr ORDER BY t.id DESC LIMIT 1
            """),
            {"repo": repo, "pr": pr},
        )
        return disposition is not None and disposition != "landed"

    async def waiting(self, repo: str) -> tuple[int, ...]:
        rows = await self._live().execute(
            text("""
                SELECT m.pr FROM train_members m JOIN trains t ON t.id=m.train_id
                JOIN github_pull_requests p ON p.repository=t.repository AND p.number=m.pr
                WHERE t.repository=:repo AND m.disposition='queued' AND p.complete
                  AND p.state='open' AND NOT EXISTS (
                    SELECT 1 FROM train_members newer JOIN trains n ON n.id=newer.train_id
                    WHERE n.repository=t.repository AND newer.pr=m.pr AND n.id>t.id)
                ORDER BY t.id,m.position
            """),
            {"repo": repo},
        )
        return tuple(rows.scalars())

    async def add(self, repo: str, train: Train) -> Train:
        pins = train.pins
        db = self._live()
        identifier = await db.scalar(
            text("""
                INSERT INTO trains
                  (repository,branch,candidate_sha,base_sha,predecessor,depth,max_size,max_depth,state)
                VALUES (:repo,:branch,:sha,:base,:parent,:depth,:size,:limit,'pending')
                RETURNING id
            """),
            {
                "repo": repo,
                "branch": train.branch,
                "sha": pins.candidate_sha,
                "base": pins.base_sha,
                "parent": pins.predecessor,
                "depth": train.depth,
                "size": train.limits.max_size,
                "limit": train.limits.max_depth,
            },
        )
        await db.execute(
            text("""
                INSERT INTO train_members (train_id,position,pr,head_sha,disposition)
                VALUES (:id,:position,:pr,:head,'active')
            """),
            [
                {"id": identifier, "position": i, "pr": m.pr, "head": m.head_sha}
                for i, m in enumerate(pins.members)
            ],
        )
        return replace(train, id=identifier)

    async def transition(self, train: Train, dispositions: Mapping[int, str]) -> None:
        result = train.result
        db = self._live()
        await db.execute(
            text("""
                UPDATE trains SET state=:state, result_id=:result, passed=:passed, failed_pr=:pr
                WHERE id=:id
            """),
            {
                "id": train.id,
                "state": train.state,
                "result": result.result_id if result else None,
                "passed": result.passed if result else None,
                "pr": result.failed_pr if result else None,
            },
        )
        if train.state in {"discarded", "failed"}:
            # A revoked comparison cannot become a landing prompt. Real landings
            # keep their links until the projection and mirror catch up.
            await db.execute(
                text("""DELETE FROM conflict_pending WHERE candidate=:sha
                     AND repository=(SELECT repository FROM trains WHERE id=:id)"""),
                {"sha": train.pins.candidate_sha, "id": train.id},
            )
        if dispositions:
            await db.execute(
                text("""
                    UPDATE train_members SET disposition=:status WHERE train_id=:id AND pr=:pr
                """),
                [
                    {"id": train.id, "status": status, "pr": pr}
                    for pr, status in dispositions.items()
                ],
            )
