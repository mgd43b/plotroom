"""Project-scoped detached jobs and one-shot handoffs in the writer's transaction."""

import json
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

from plotroom.core.events import format_time
from plotroom.core.remote_jobs import Cancellation, JobResult, JobTarget, RemoteJob


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _targets(targets: frozenset[JobTarget]) -> str:
    return json.dumps([[t.host, t.name, t.root] for t in targets])


# Filter before paging so a removed target cannot block the rest of the queue.
_ALLOWED = """
    SELECT j.* FROM remote_jobs j JOIN json_each(:targets) t
    ON j.host=json_extract(t.value, '$[0]') AND j.name=json_extract(t.value, '$[1]')
    AND j.root=json_extract(t.value, '$[2]') WHERE j.project=:project
"""


# A completed job may still have an outstanding cancellation outcome to reconcile.
_OUTSTANDING = """
    AND ((receipt IS NULL AND observation NOT IN ('not_started', 'canceled', 'lost'))
         OR EXISTS (SELECT 1 FROM remote_cancels c WHERE c.project=j.project
                    AND c.request=j.request AND c.state='dispatched'))
"""


def _job(row: Row[Any]) -> RemoteJob:
    return RemoteJob(
        project=row.project,
        request=row.request,
        lane=row.lane,
        worker=row.worker,
        target=JobTarget(row.host, row.name, row.root),
        job_id=row.job_id,
        dispatched_at=_time(row.dispatched_at),
        instance=row.instance,
        observation=row.observation,
        observed_at=_time(row.observed_at),
        receipt=JobResult(**json.loads(row.receipt)) if row.receipt else None,
        collected_at=_time(row.collected_at),
        attempts=row.attempts,
        retry_at=_time(row.retry_at),
    )


def _cancel(row: Row[Any]) -> Cancellation:
    return Cancellation(
        row.project,
        row.request,
        row.cancel_id,
        row.state,
        datetime.fromisoformat(row.requested_at),
        _time(row.expires_at),
    )


class SqliteRemoteJobs:
    def __init__(self, live: Callable[[], AsyncConnection]) -> None:
        self._live = live

    async def find(self, project: str, request: str) -> RemoteJob | None:
        rows = await self._live().execute(
            text("SELECT * FROM remote_jobs WHERE project=:project AND request=:request"),
            {"project": project, "request": request},
        )
        return _job(row) if (row := rows.one_or_none()) else None

    async def unresolved(self, project: str, lane: str, host: str, name: str) -> bool:
        rows = await self._live().execute(
            text("""SELECT 1 FROM remote_jobs WHERE project=:project AND lane=:lane
                    AND host=:host AND name=:name AND instance IS NULL
                    AND observation != 'not_started' LIMIT 1"""),
            {"project": project, "lane": lane, "host": host, "name": name},
        )
        return rows.first() is not None

    async def outstanding(self, project: str, lane: str) -> bool:
        rows = await self._live().execute(
            text(
                "SELECT 1 FROM remote_jobs j WHERE project=:project AND lane=:lane "  # noqa: S608
                "AND dispatched_at IS NOT NULL " + _OUTSTANDING + " LIMIT 1"
            ),
            {"project": project, "lane": lane},
        )
        return rows.first() is not None

    async def save(self, job: RemoteJob) -> None:
        await self._live().execute(
            text("""
                INSERT INTO remote_jobs (
                    project, request, lane, worker, host, name, root, job_id, dispatched_at,
                    instance, observation, observed_at, receipt, collected_at, attempts, retry_at
                ) VALUES (
                    :project, :request, :lane, :worker, :host, :name, :root, :job_id,
                    :dispatched_at, :instance, :observation, :observed_at, :receipt,
                    :collected_at, :attempts, :retry
                ) ON CONFLICT(project, request) DO UPDATE SET
                    dispatched_at=excluded.dispatched_at, instance=excluded.instance,
                    observation=excluded.observation, observed_at=excluded.observed_at,
                    receipt=excluded.receipt, collected_at=excluded.collected_at,
                    attempts=excluded.attempts, retry_at=excluded.retry_at
            """),
            {
                "project": job.project,
                "request": job.request,
                "lane": job.lane,
                "worker": job.worker,
                **asdict(job.target),
                "job_id": job.job_id,
                "dispatched_at": format_time(job.dispatched_at) if job.dispatched_at else None,
                "instance": job.instance,
                "observation": job.observation,
                "observed_at": format_time(job.observed_at) if job.observed_at else None,
                "receipt": json.dumps(asdict(job.receipt)) if job.receipt else None,
                "collected_at": format_time(job.collected_at) if job.collected_at else None,
                "attempts": job.attempts,
                "retry": format_time(job.retry_at) if job.retry_at else None,
            },
        )

    async def due(
        self, project: str, now: datetime, targets: frozenset[JobTarget]
    ) -> list[RemoteJob]:
        rows = await self._live().execute(
            text(_ALLOWED + " AND retry_at<=:now ORDER BY retry_at, request LIMIT 64"),
            {"project": project, "now": format_time(now), "targets": _targets(targets)},
        )
        return [_job(row) for row in rows]

    async def pending(
        self, project: str, lane: str, worker: str, targets: frozenset[JobTarget], after: str
    ) -> list[RemoteJob]:
        rows = await self._live().execute(
            text(
                _ALLOWED
                + " AND lane=:lane AND worker=:worker AND request>:after "
                + _OUTSTANDING
                + " ORDER BY request LIMIT 20"
            ),
            {
                "project": project,
                "lane": lane,
                "worker": worker,
                "after": after,
                "targets": _targets(targets),
            },
        )
        return [_job(row) for row in rows]

    async def cancellation(self, project: str, cancel_id: str) -> Cancellation | None:
        rows = await self._live().execute(
            text("SELECT * FROM remote_cancels WHERE project=:project AND cancel_id=:cancel_id"),
            {"project": project, "cancel_id": cancel_id},
        )
        return _cancel(row) if (row := rows.one_or_none()) else None

    async def active(self, project: str, request: str) -> Cancellation | None:
        rows = await self._live().execute(
            text("""SELECT * FROM remote_cancels WHERE project=:project AND request=:request
                    AND state IN ('pending', 'dispatched', 'canceled')"""),
            {"project": project, "request": request},
        )
        return _cancel(row) if (row := rows.one_or_none()) else None

    async def save_cancel(self, cancel: Cancellation) -> None:
        await self._live().execute(
            text("""
                INSERT INTO remote_cancels (
                    project, request, cancel_id, state, requested_at, expires_at
                )
                VALUES (:project, :request, :cancel_id, :state, :requested_at, :expires_at)
                ON CONFLICT(project, cancel_id) DO UPDATE SET state=excluded.state
            """),
            {
                "project": cancel.project,
                "request": cancel.request,
                "cancel_id": cancel.cancel_id,
                "state": cancel.state,
                "requested_at": format_time(cancel.requested_at),
                "expires_at": format_time(cancel.expires_at) if cancel.expires_at else None,
            },
        )
