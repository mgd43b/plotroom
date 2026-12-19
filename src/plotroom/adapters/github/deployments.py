"""Bounded deployment-status polling with durable progress through history."""

import json
import logging
import re
from collections import Counter
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any

import httpx

from plotroom.adapters.github import GitHubRateLimited, GitHubUnavailable
from plotroom.adapters.github.read import GitHubReadClient, Row, number, obj, rows, string
from plotroom.core.events import NewEvent
from plotroom.core.github import FetchCursor
from plotroom.core.lanes import infer_lane
from plotroom.core.reports import (
    DEPLOY_STATUS,
    GITHUB_DEPLOY_STATES,
    deploy_fields,
    validate_report_sha,
)

if TYPE_CHECKING:
    from plotroom.core.ledger import Ledger
    from plotroom.core.unit_of_work import UnitOfWork

log = logging.getLogger("plotroom.github")
# DeploymentState includes lifecycle values that are not DeploymentStatusState events.
_DEPLOYMENT_ONLY = {"abandoned", "active", "destroyed"}
_STATUS_NAMES = {state.upper(): state for state in GITHUB_DEPLOY_STATES | _DEPLOYMENT_ONLY}
DEPLOYMENTS = "deployments"
_PENDING_DEPLOYMENTS = "deployment_pending"
_HEAD_DEPLOYMENTS = 2
_PENDING_BATCH = 2
_PENDING_LIMIT = 64
_MAX_STATE_NAMES = 16
_SWEEP_BATCH = 8
_READ_ERRORS = (
    GitHubUnavailable,
    httpx.RequestError,
    KeyError,
    ValueError,
    TypeError,
    OverflowError,
)


class _Rejects:
    """The rows a poll could not use, by kind and reason, so each is logged once per poll."""

    def __init__(self) -> None:
        self._counts: Counter[tuple[str, str]] = Counter()
        self._states: Counter[str] = Counter()

    def unsupported(self, state: str, token: str) -> None:
        # Only short enum tokens may reach the log. Reject even short credential prefixes.
        if (
            not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,31}", state)
            or token in state
            or re.search(
                r"gh[pousr]_|github_pat_|bearer|token_|sk-|xox[baprs]-|AKIA", state, re.IGNORECASE
            )
        ):
            state = "<redacted>"
        elif (
            state not in self._states
            and len(self._states.keys() - {"<redacted>", "<other>"}) >= _MAX_STATE_NAMES
        ):
            state = "<other>"
        self._states[state] += 1

    def add(self, kind: str, exc: Exception) -> None:
        # Validators raise fixed messages; a missing field is named by its key, never its value.
        reason = (
            f"missing field {exc.args[0]}" if isinstance(exc, KeyError) and exc.args else str(exc)
        )
        self._counts[kind, reason or type(exc).__name__] += 1

    def report(self, extra: dict[str, str]) -> None:
        for (kind, reason), count in self._counts.items():
            log.warning(
                "GitHub %s was invalid: %s (%d this poll)",
                kind,
                reason,
                count,
                extra=extra,
            )
        for state, count in self._states.items():
            log.warning(
                "GitHub deployment status row was invalid: unsupported deployment state %s "
                "(%d this poll)",
                state,
                count,
            )
        self._counts.clear()
        self._states.clear()


async def poll_deployments(
    ledger: Ledger, api: GitHubReadClient, client: httpx.AsyncClient, token: str, as_of: str
) -> None:
    """Refresh the newest deployments and visit a bounded slice of older ones per poll."""
    repository = api.repository
    cursor = await ledger.fetch_cursor(repository, DEPLOYMENTS)
    page, offset = (1, 0) if cursor is None else map(int, cursor.watermark.split(":"))
    extra = {"project": ledger.project_id}
    try:
        newest, has_older = await api.page(client, token, "/deployments", 1)
    except GitHubRateLimited:
        raise
    except _READ_ERRORS:
        log.warning("GitHub deployment refresh failed", extra=extra)
        return

    if not has_older and page > 1:
        page, offset = 1, 0
    current, more = newest, has_older
    if page > 1:
        try:
            current, more = await api.page(client, token, "/deployments", page)
        except GitHubRateLimited:
            raise
        except _READ_ERRORS:
            log.warning("GitHub deployment history refresh failed", extra=extra)
            # A page can disappear when deployments are deleted between polls.
            current, more = [], False

    end = offset + _SWEEP_BATCH
    pending_cursor = await ledger.fetch_cursor(repository, _PENDING_DEPLOYMENTS)
    queued = rows(json.loads(pending_cursor.watermark)) if pending_cursor else []
    pending = {number(row["id"]): row for row in queued}
    scanned: set[int] = set()
    rejected: set[int] = set()  # deployments a slice already counted as invalid
    rejects = _Rejects()
    candidates = [*newest[:_HEAD_DEPLOYMENTS], *queued[:_PENDING_BATCH], *current[offset:end]]
    try:
        for row in candidates:
            try:
                deployment_id = number(row["id"])
            except _READ_ERRORS as exc:
                rejects.add("deployment row", exc)
                continue
            if deployment_id in rejected:
                continue  # the newest slice and the sweep can both carry one row
            try:
                validate_report_sha(string(row["sha"]))  # a bad one would fail every status read
            except _READ_ERRORS as exc:
                rejected.add(deployment_id)
                rejects.add("deployment row", exc)
                continue
            if deployment_id in scanned:
                continue
            scanned.add(deployment_id)
            try:
                follow = await _poll_statuses(
                    ledger, api, client, token, row, deployment_id, as_of, rejects
                )
            except GitHubRateLimited:
                raise
            except _READ_ERRORS:
                follow = pending.get(deployment_id)
                log.warning("GitHub deployment status refresh failed", extra=extra)
            pending.pop(deployment_id, None)
            if follow is not None:
                pending[deployment_id] = follow
    finally:
        rejects.report(extra)
        remaining = list(pending.values())[-_PENDING_LIMIT:]
        if remaining != queued:
            progress = FetchCursor(
                json.dumps(remaining), as_of, pending_cursor.generation + 1 if pending_cursor else 1
            )
            await ledger.run(
                "system",
                lambda uow: uow.save_fetch_cursor(repository, _PENDING_DEPLOYMENTS, progress),
            )

    next_page = page + 1 if more else 1
    watermark = f"{page}:{end}" if end < len(current) else f"{next_page}:0"
    if watermark != (cursor.watermark if cursor else "1:0"):
        progress = FetchCursor(watermark, as_of, cursor.generation + 1 if cursor else 1)
        await ledger.run(
            "system", lambda uow: uow.save_fetch_cursor(repository, DEPLOYMENTS, progress)
        )


async def poll_deployment(
    ledger: Ledger,
    api: GitHubReadClient,
    client: httpx.AsyncClient,
    token: str,
    identifier: int,
    as_of: str,
) -> None:
    """Refresh one deployment named by a webhook: read it from GitHub, then its statuses.

    The deployment row comes from ``/deployments/{id}``, never from the delivery. The poll's
    sweep keeps its own progress; this read leaves it alone.
    """
    extra = {"project": ledger.project_id}
    rejects = _Rejects()
    try:
        row = obj(await api.get(client, token, f"/deployments/{number(identifier)}"))
        if number(row["id"]) != identifier:
            raise ValueError("GitHub returned a different deployment")
        validate_report_sha(string(row["sha"]))
    except GitHubRateLimited:
        raise
    except _READ_ERRORS:
        log.warning("GitHub deployment refresh failed", extra=extra)
        return
    try:
        await _poll_statuses(ledger, api, client, token, row, identifier, as_of, rejects)
    except GitHubRateLimited:
        raise
    except _READ_ERRORS:
        log.warning("GitHub deployment status refresh failed", extra=extra)
    finally:
        rejects.report(extra)


async def _poll_statuses(
    ledger: Ledger,
    api: GitHubReadClient,
    client: httpx.AsyncClient,
    token: str,
    deployment: Row,
    identifier: int,
    as_of: str,
    rejects: _Rejects,
) -> Row | None:
    resource = f"deployment_statuses/{identifier}"
    path = f"/deployments/{identifier}/statuses"
    recent, has_history = await api.raw_page(client, token, path, 1)
    cursor = await ledger.fetch_cursor(api.repository, resource)
    page = int(cursor.watermark) if cursor else 2
    history: list[Any] = []
    watermark = "2"
    rate_limit = None
    if has_history:
        watermark = str(page)
        try:
            history, more = await api.raw_page(client, token, path, page)
        except GitHubRateLimited as exc:
            rate_limit = exc
        except _READ_ERRORS:
            log.warning(
                "GitHub deployment status history refresh failed",
                extra={"project": ledger.project_id},
            )
        else:
            watermark = str(page + 1 if more else 2)
    sha = validate_report_sha(string(deployment["sha"]))
    ref = string(deployment.get("ref") or "")
    branch = ref.removeprefix("refs/heads/")
    if branch == sha or branch.startswith("refs/"):
        branch = ""

    def read_event(row: Any) -> NewEvent | None:
        try:
            status = obj(row)
            raw = string(status["state"])
            state = _STATUS_NAMES.get(raw, raw)
            if state in _DEPLOYMENT_ONLY:
                return None
            if state not in GITHUB_DEPLOY_STATES:
                rejects.unsupported(raw, token)
                return None
            return _status_event(api.repository, deployment, identifier, sha, status, state)
        except (KeyError, ValueError, TypeError, OverflowError) as exc:
            rejects.add("deployment status row", exc)
            return None

    # An unreadable newest row cannot make an older terminal status current.
    latest = [read_event(row) for row in recent]
    events = [event for event in latest if event is not None]
    events.extend(event for row in history if (event := read_event(row)) is not None)
    if events:
        unseen = await ledger.run("system", lambda uow: _unseen(uow, events))
        for event in unseen:
            await ledger.run("system", partial(_record, branch=branch, event=event))
    if rate_limit is not None:
        raise rate_limit
    if watermark != (cursor.watermark if cursor else "2"):
        progress = FetchCursor(watermark, as_of, cursor.generation + 1 if cursor else 1)
        await ledger.run(
            "system", lambda uow: uow.save_fetch_cursor(api.repository, resource, progress)
        )
    if latest and latest[0] is not None and latest[0].fields["finished"]:
        return None
    environment = deployment.get("environment")
    return {
        "id": identifier,
        "sha": sha,
        "ref": ref if len(ref) <= 1024 else "",
        "environment": environment
        if isinstance(environment, str) and len(environment) <= 255
        else "",
    }


def _status_event(
    repository: str, deployment: Row, identifier: int, sha: str, status: Row, state: str
) -> NewEvent:
    status_id = number(status["id"])
    environment = status.get("environment")
    if environment is None or environment == "":
        environment = deployment["environment"]
    fields = deploy_fields(string(environment), sha, state, github=True)
    return NewEvent(
        "deploy",
        DEPLOY_STATUS,
        f"github:{repository}:{identifier}:{status_id}",
        {**fields, "repository": repository, "deployment_id": identifier, "status_id": status_id},
    )


async def _unseen(uow: UnitOfWork, events: list[NewEvent]) -> list[NewEvent]:
    return [
        event
        for event in events
        if await uow.find_event(event.source, event.kind, event.upstream_id) is None
    ]


async def _record(uow: UnitOfWork, branch: str, event: NewEvent) -> None:
    lane = await infer_lane(uow, branch=branch) if branch else None
    await uow.append(replace(event, lane_id=lane))
