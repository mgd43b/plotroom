"""Work-item proof on the project writer's current SQLite connection."""

import json
from collections.abc import Callable
from dataclasses import asdict

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from plotroom.core.evidence import Check, CheckKey, Proof, Receipt, Release, Requirements

AFFECTED_GAPS = text("""
    SELECT DISTINCT json_extract(context, '$.work_item') AS ref
    FROM next_items
    WHERE kind = 'evidence_gap' AND state != 'closed'
      AND json_extract(context, '$.assignment') IN (SELECT value FROM json_each(:keys))
      AND json_extract(context, '$.work_item') > :after
    ORDER BY ref LIMIT 64
""")


class SqliteEvidence:
    def __init__(self, live: Callable[[], AsyncConnection]) -> None:
        self._live = live

    async def routes_for_lane(self, lane: str) -> tuple[str, ...]:
        rows = await self._live().execute(
            text("SELECT action_kind FROM routes WHERE lane=:lane"), {"lane": lane}
        )
        return tuple(rows.scalars())

    async def affected_gaps(self, after: str, keys: set[str]) -> tuple[str, ...]:
        rows = await self._live().execute(
            AFFECTED_GAPS, {"keys": json.dumps(sorted(keys)), "after": after}
        )
        return tuple(rows.scalars())

    async def current(self, work_item: str) -> Requirements | None:
        rows = (
            await self._live().execute(
                text("""
                SELECT version, kind, environment, route, minimum_release
                FROM evidence_requirements
                WHERE work_item=:work_item AND version=(
                  SELECT max(version) FROM evidence_requirements WHERE work_item=:work_item
                )
                ORDER BY position
            """),
                {"work_item": work_item},
            )
        ).all()
        if not rows:
            return None
        checks = tuple(Check(r.kind, r.environment, r.route, r.minimum_release) for r in rows)
        return Requirements(work_item, rows[0].version, checks)

    async def add(self, definition: Requirements) -> None:
        await self._live().execute(
            text("""
                INSERT INTO evidence_requirements
                    (work_item, version, kind, environment, route, minimum_release, position)
                VALUES (:work_item, :version, :kind, :environment, :route,
                        :minimum_release, :position)
            """),
            [
                {
                    "work_item": definition.work_item,
                    "version": definition.version,
                    "position": index,
                    **asdict(check),
                }
                for index, check in enumerate(definition.checks)
            ],
        )

    async def tracked(
        self, after: str, environment: str | None, route: str | None
    ) -> tuple[str, ...]:
        if route is not None:
            rows = await self._live().execute(
                text("""
                    SELECT DISTINCT r.work_item FROM evidence_requirements r
                    WHERE r.route=:route AND r.work_item > :after
                      AND r.version=(SELECT max(version) FROM evidence_requirements
                                     WHERE work_item=r.work_item)
                    ORDER BY r.work_item LIMIT 64
                """),
                {"after": after, "route": route},
            )
            return tuple(rows.scalars())
        rows = await self._live().execute(
            text("""
                SELECT DISTINCT r.work_item FROM evidence_requirements r
                WHERE r.work_item > :after AND (:environment IS NULL OR r.environment=:environment)
                  AND r.version=(SELECT max(version) FROM evidence_requirements
                                 WHERE work_item=r.work_item)
                ORDER BY r.work_item LIMIT 64
            """),
            {"after": after, "environment": environment},
        )
        return tuple(rows.scalars())

    async def latest(self, key: CheckKey, project: str) -> Proof | None:
        row = (
            await self._live().execute(
                text("""
                SELECT * FROM evidence_receipts
                WHERE work_item=:work_item AND version=:version AND kind=:kind
                  AND environment=:environment
                ORDER BY sequence DESC LIMIT 1
            """),
                asdict(key),
            )
        ).first()
        if not row:
            return None
        receipt = Receipt(
            project=project,
            **asdict(key),
            lane=row.lane,
            sequence=row.sequence,
            passed=bool(row.passed),
            reference=row.reference,
            release=row.release,
            reason=row.reason,
        )
        return Proof(receipt, row.role, row.observed_at)

    async def record(self, proof: Proof) -> None:
        await self._live().execute(
            text("""
                INSERT INTO evidence_receipts
                    (work_item, version, kind, environment, sequence, lane, role,
                     passed, reference, release, reason, observed_at)
                VALUES (:work_item, :version, :kind, :environment, :sequence, :lane, :role,
                        :passed, :reference, :release, :reason, :observed_at)
            """),
            proof.render(),
        )

    async def released(self, environment: str, lane: str, order: tuple[str, ...]) -> str | None:
        return await self._live().scalar(
            text("""
                SELECT release FROM json_each(:ordering) AS rank
                JOIN evidence_releases ON release=rank.value
                WHERE environment=:environment AND lane=:lane ORDER BY rank.key DESC LIMIT 1
            """),
            {"environment": environment, "lane": lane, "ordering": json.dumps(order)},
        )

    async def observed(self, environment: str, lane: str, release: str) -> bool:
        return bool(
            await self._live().scalar(
                text("""
                SELECT 1 FROM evidence_releases
                WHERE environment=:environment AND lane=:lane AND release=:release
            """),
                {"environment": environment, "lane": lane, "release": release},
            )
        )

    async def observe(self, fact: Release, role: str, observed_at: str) -> None:
        await self._live().execute(
            text("""
                INSERT INTO evidence_releases (environment, lane, release, role, observed_at)
                VALUES (:environment, :lane, :release, :role, :observed_at)
            """),
            {**asdict(fact), "role": role, "observed_at": observed_at},
        )

    async def request(self, key: CheckKey, release: str | None) -> None:
        await self._live().execute(
            text("""
                INSERT INTO evidence_requests (work_item, version, kind, environment, release)
                VALUES (:work_item, :version, :kind, :environment, :release)
                ON CONFLICT DO UPDATE SET release=excluded.release
                WHERE release IS NOT excluded.release
            """),
            {**asdict(key), "release": release},
        )

    async def requested(self, key: CheckKey) -> str | None:
        return await self._live().scalar(
            text("""
                SELECT release FROM evidence_requests
                WHERE work_item=:work_item AND version=:version
                  AND kind=:kind AND environment=:environment
            """),
            asdict(key),
        )
