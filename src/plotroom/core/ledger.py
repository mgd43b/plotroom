"""The ledger: the one write path into a project's event log (AD-2, AD-3, AD-14)."""

from __future__ import annotations

import asyncio
import copy
import math
from collections.abc import Awaitable, Callable, Collection, Mapping
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from fnmatch import fnmatchcase
from functools import partial
from typing import Any
from uuid import uuid4

from plotroom.core.actions import ACTION_PAGE_SIZE, Action, QueuedAction
from plotroom.core.ask_checks import DEFAULT_ASK_STALE_DAYS
from plotroom.core.briefs import BRIEF, BriefSettings
from plotroom.core.catalog import Catalog
from plotroom.core.checklists import HeadMove, invalidate_checklist, moved_checklist_heads
from plotroom.core.claim_activity import BranchActivity, BranchObservation, record_item_activity
from plotroom.core.claim_release import RELEASE_PROPOSAL, CheckBranches, ClaimPolicy
from plotroom.core.claims import PR_CLAIM_OVERLAP, TICKET_TREE_MOVE, Claim, sync_items
from plotroom.core.commands import COMMAND_APPENDER, command_kind
from plotroom.core.conflicts import REMERGE, WARNING, ConflictMonitor, set_candidate
from plotroom.core.decision_log import reference_fields
from plotroom.core.events import (
    AppendResult,
    Event,
    LedgerError,
    NewEvent,
    format_time,
    is_json,
    validate_fields,
)
from plotroom.core.evidence import EVIDENCE_ITEMS, Evidence, Requirements, read_requirements
from plotroom.core.github import (
    PULL_REQUESTS,
    SNAPSHOT_HEALTH,
    FetchCursor,
    FetchRetry,
    GitHubSummary,
    ObservedPull,
    PullBackfill,
    PullRequest,
    ReadInterrupted,
    apply_pull_page,
    apply_pull_poll,
    apply_pull_read,
    save_pull_backfill,
    valid_git_sha,
)
from plotroom.core.github_projection import GitHubResource
from plotroom.core.history import HistoryWindow
from plotroom.core.intake import record_claude
from plotroom.core.lane_binding import SessionCheckout, SessionScope, session_scope
from plotroom.core.lanes import (
    HeadNotProjected,
    MergeNotProjected,
    ProjectionRefusal,
    settlement_candidates,
)
from plotroom.core.main_red import JOB_LOGS
from plotroom.core.merge_controller import (
    ACTIVE_MERGE_ITEMS,
    MERGE_READY,
    reconcile_merge_controller,
)
from plotroom.core.merge_gate import (
    MAIN_CI_READ_EXPIRED,
    AdvisedGateVerdict,
    GatePolicy,
    GateSnapshot,
    GateVerdict,
    evaluate_gate,
    observation_time,
)
from plotroom.core.next_items import Item
from plotroom.core.operator_goals import report_goals, validate_goal_name
from plotroom.core.outbox import reconcile_staged_holds
from plotroom.core.pickup import enqueue_urgent, owns_worker_lane, replay_lease
from plotroom.core.pickup_stops import WORKER_STOPPED, LaneMonitor, monitor_lanes
from plotroom.core.pulls import PULL_READERS, PULL_STATES, PullListing
from plotroom.core.remote_jobs import validate_job_key
from plotroom.core.roles import OBSERVER, OwnershipView, board_read_role, role_family
from plotroom.core.run_reports import validate_identity
from plotroom.core.search import SemanticSearch
from plotroom.core.search_sources import PRIVATE_KINDS, SEARCH_KINDS
from plotroom.core.train_holds import HoldRouting
from plotroom.core.trains import (
    FixtureTrainQueue,
    Train,
    TrainLimits,
    TrainPins,
    TrainQueue,
    TrainResult,
    TrainVerdict,
    authorize_train,
)
from plotroom.core.triggers import trigger_snapshot_is_too_deep
from plotroom.core.unit_of_work import UnitOfWork
from plotroom.core.watchers import Watchers
from plotroom.core.worker_ci import WORKER_CI_REFUSAL, PullCi, worker_slug
from plotroom.core.writer import ProjectWriter
from plotroom.ports.clock import Clock
from plotroom.ports.conflicts import Candidate, ConflictChecker
from plotroom.ports.search import MAX_SEARCH_LIMIT, MAX_SEARCH_QUERY_LENGTH, Search, SearchPage
from plotroom.ports.session_reader import SessionEvent
from plotroom.ports.store import Board, ConflictStore, Store, Transaction
from plotroom.ports.work_items import WorkItem, WorkItemSource

_MAX_ARCHIVE_PREVIEW = 200
_WAITING_FOR_GITHUB = "waiting for the first GitHub poll"
# A refusal the poller has not re-observed for this long no longer shows in the snapshot.
REFUSAL_WINDOW = timedelta(minutes=15)


@dataclass(frozen=True)
class CommandResult:
    """What a command returned; ``replayed`` is true when it is the first call's stored result."""

    result: dict[str, Any]
    replayed: bool


def _check_role(role: str) -> str:
    try:
        return role_family(role)
    except ValueError as exc:
        raise LedgerError("invalid", str(exc)) from None


def _search_time(value: str | None, label: str) -> str | None:
    if value is None:
        return None
    try:
        if (parsed := observation_time(value)) is not None:
            return format_time(parsed)
    except OverflowError:
        pass
    raise LedgerError("invalid", f"{label} must be a timestamp with a timezone")


def _consume_write_failure(future: asyncio.Future[None]) -> None:
    if not future.cancelled():
        future.exception()


class Ledger:
    """One project's event log: typed appends and deduplicated commands, one transaction each."""

    def __init__(
        self,
        store: Store,
        catalog: Catalog,
        clock: Clock,
        *,
        watcher_roles: tuple[str, ...] = (),
        wait_cap: int = 240,
        github_repository: str | None = None,
        conflict_checker: ConflictChecker | None = None,
        train_limits: TrainLimits | None = None,
        claim_policy: ClaimPolicy | None = None,
        merge_gate_policy: GatePolicy | None = None,
        github_tree_path: str | None = None,
        session_workers: Mapping[str, str] | None = None,
        drain_enabled: bool = False,
        bridge_workers: tuple[str, ...] | None = None,
        relay_board: str | None = None,
        brief_settings: BriefSettings | None = None,
        live_merge_controller: bool = False,
        merge_clerk: Callable[[], Awaitable[bool]] | None = None,
        fixture_merge_enabled: bool = False,
        fixture_branch_updates: bool = False,
        human_login: str | None = None,
        ask_stale_days: int = DEFAULT_ASK_STALE_DAYS,
        search: Search | None = None,
        semantic_search: SemanticSearch | None = None,
    ) -> None:
        if search is not None and search.project_id != store.project_id:
            raise ValueError("a ledger and its search index must belong to the same project")
        if semantic_search is not None and semantic_search.index.project_id != store.project_id:
            raise ValueError("a ledger and its embedding index must belong to the same project")
        self._store = store
        self._search = search
        self._semantic_search = semantic_search
        self._job_settings = (store.project_id, catalog.remote_jobs)
        self._catalog = catalog
        self.evidence_source: WorkItemSource | None = None
        self._clock = clock
        self._writer = ProjectWriter(store)
        self.watchers = Watchers(watcher_roles)
        self._wait_cap = wait_cap
        self._bridge_workers = bridge_workers
        self._hold_routing = HoldRouting(
            catalog.delivery_routes, catalog.shared_workers, relay_board, drain_enabled
        )
        self.github_repository = github_repository
        self.claim_policy = claim_policy
        self.claim_branches: set[str] = set()
        self.read_claim_branches: (
            Callable[[list[str]], Awaitable[list[BranchObservation]]] | None
        ) = None
        if train_limits and (not github_repository or not isinstance(store, ConflictStore)):
            raise TypeError("train tracking requires a GitHub project with a gate reader")
        self.train_limits = train_limits
        self._train_reader: ConflictStore | None = (
            store if train_limits and isinstance(store, ConflictStore) else None
        )
        self._conflicts = None
        if github_repository and conflict_checker:
            if not isinstance(store, ConflictStore):
                raise TypeError("configured store cannot read conflict advice")
            self._conflicts = ConflictMonitor(github_repository, conflict_checker, store)
        self._merge_gate_policy = merge_gate_policy or GatePolicy()
        if self._merge_gate_policy.scale_mode:
            self._merge_gate_policy = replace(
                self._merge_gate_policy, scale_ready=self._scale_ready
            )
        self._github_tree_path = github_tree_path
        self._live_merge_controller = live_merge_controller
        self._merge_clerk = merge_clerk
        self.confirm_merge_gate: Callable[[GateSnapshot], Awaitable[GateSnapshot | None]] | None = (
            None
        )
        # An open PR as GitHub reports it now, or None when it cannot say. The second argument
        # is the head asked about.
        self.read_open_pull: Callable[[int, str], Awaitable[ObservedPull | None]] | None = None
        # A PR in any state as GitHub reports it now, or None when it cannot say.
        self.read_pull: Callable[[int, str], Awaitable[ObservedPull | None]] | None = None
        # Whether the second head only merges the default branch into the first; False when
        # it does anything else or GitHub cannot say.
        self.read_head_merge: Callable[[str, str], Awaitable[bool]] | None = None
        self._fixture_merge_enabled = fixture_merge_enabled
        self._fixture_branch_updates = fixture_branch_updates
        self.github_error = _WAITING_FOR_GITHUB if github_repository else None
        self.github_capabilities: Callable[[], dict[str, Any]] | None = None
        self.github_poll: dict[str, Any] | None = None
        self.scale_confirmed: Callable[[GateSnapshot], bool] | None = None
        self.scale_refreshing = False
        self.scale_reconcile_due = False
        self._github_error_revision = 0
        self._github_hold_until: str | None = None
        self._github_webhook_poll_at: str | None = None
        # True from a first walk's first deferred page until the pull request list cursor exists
        # (the final page saved it). A provider error, a rate limit or a cancel leaves it set: the
        # board is still half projected, so no transaction reconciles it until a walk ends.
        self._first_walk_open = False
        # A reopened ledger does not inherit the previous daemon's health.
        self._github_snapshot_epoch = uuid4().hex
        self.session_workers = dict(session_workers or {})
        self._drain_enabled = drain_enabled
        self._brief_settings = brief_settings or BriefSettings()
        self._human_login = human_login
        self._ask_stale_days = ask_stale_days
        self._stopping = asyncio.Event()

    @property
    def commit_signal(self) -> asyncio.Event:
        return self._writer.commit_signal

    @property
    def merge_gate_policy(self) -> GatePolicy:
        return self._merge_gate_policy

    async def pending_action(self) -> Action | None:
        return await self._store.pending_action()

    async def pending_actions(
        self,
        *,
        after: int,
        skip_branch_updates: bool,
        skip_controller_merges: bool = False,
        skip_bridge_workers: tuple[str, ...] | None = None,
    ) -> tuple[QueuedAction, ...]:
        return await self._store.pending_actions(
            after=after,
            limit=ACTION_PAGE_SIZE,
            skip_branch_updates=skip_branch_updates,
            skip_controller_merges=skip_controller_merges,
            skip_bridge_workers=skip_bridge_workers,
        )

    @property
    def project_id(self) -> str:
        return self._store.project_id

    async def search(
        self, text: str, kinds: tuple[str, ...] | None, limit: int, *, role: str = "system"
    ) -> SearchPage:
        visible = SEARCH_KINDS
        if _check_role(board_read_role(role)) != "orchestrator":
            visible -= PRIVATE_KINDS
        if self._search is None:
            raise LedgerError("unavailable", "the project search index is unavailable")
        if not text.strip() or len(text) > MAX_SEARCH_QUERY_LENGTH or "\x00" in text:
            raise LedgerError(
                "invalid", f"search text must contain 1 to {MAX_SEARCH_QUERY_LENGTH} characters"
            )
        if not 1 <= limit <= MAX_SEARCH_LIMIT:
            raise LedgerError("invalid", f"search limit must be between 1 and {MAX_SEARCH_LIMIT}")
        if kinds is not None:
            # A private kind is a search kind other roles get no hits for, as before; only a kind
            # that is no search kind at all is refused.
            if unknown := sorted(set(kinds) - SEARCH_KINDS):
                listed = ", ".join(sorted(visible))
                raise LedgerError(
                    "invalid",
                    f"unknown search kinds {', '.join(map(repr, unknown))}; search covers "
                    f"recorded events and texts, not open items, and its kinds for this role are: "
                    f"{listed} (use next's kind for open items)",
                )
            visible = visible.intersection(kinds)
        selected = tuple(sorted(visible))
        if self._semantic_search is not None:
            return await self._semantic_search.query(
                self._search, self.project_id, text.strip(), selected, limit
            )
        return await self._search.query(self.project_id, text.strip(), selected, limit)

    async def search_acknowledged(
        self, role: str, kind: str, since: str | None, before: str | None, offset: int, limit: int
    ) -> tuple[int, list[dict[str, Any]]]:
        _check_role(role)
        if kind not in self._catalog.items:
            raise LedgerError("invalid", f"unknown item kind {kind!r}")
        if not 0 <= offset <= 2**63 - 1:
            raise LedgerError("invalid", "offset must be a nonnegative SQLite integer")
        if not 1 <= limit <= MAX_SEARCH_LIMIT:
            raise LedgerError("invalid", f"search limit must be between 1 and {MAX_SEARCH_LIMIT}")
        start, end = _search_time(since, "since"), _search_time(before, "before")
        if start is not None and end is not None and start >= end:
            raise LedgerError("invalid", "since must be earlier than before")
        return await self._store.read_acknowledged(
            board_read_role(role), kind, start, end, offset, limit
        )

    def start(self) -> None:
        self._stopping.clear()
        self._writer.start()

    async def clean_disabled_merge_items(self) -> None:
        if not self._live_merge_controller:

            async def clear(uow: UnitOfWork) -> None:
                for kind in ACTIVE_MERGE_ITEMS:
                    for subject in sorted(await uow.active_item_subjects(kind)):
                        await uow.clear_item(kind, subject)

            await self.run("system", clear)

    async def remote_job_read(
        self,
        role: str,
        lane: str,
        *,
        request: str | None = None,
        after: str = "",
        cancel_id: str | None = None,
        checkout: SessionCheckout | None = None,
    ) -> dict[str, Any]:
        if not self._catalog.remote_jobs:
            raise LedgerError("unavailable", "remote jobs are disabled")

        async def read(tx: Transaction) -> dict[str, Any]:
            uow = UnitOfWork(
                tx, self._catalog.events, self._clock, role=role, job_settings=self._job_settings
            )
            jobs = uow.jobs
            assert jobs is not None
            if request is None:
                if _check_role(role) != "worker":
                    raise LedgerError("forbidden", "only the assigned worker may read this inbox")
                scope = await self._session_scope(uow, role, checkout)
                view = OwnershipView(
                    role, uow.find_event, uow.find_item, uow.find_lane, uow.find_budget, scope
                )
                if not await owns_worker_lane(
                    view, {"lane": lane}, shared_workers=self._catalog.shared_workers
                ):
                    raise LedgerError("forbidden", "worker does not own this lane")
                return {"items": await jobs.inbox(lane, after)}
            if role != "orchestrator":
                raise LedgerError("forbidden", "only the orchestrator may inspect job results")
            job = await jobs.inspect(lane, request)
            result = job.render()
            if cancel_id is not None:
                cancel = await jobs.store.cancellation(self.project_id, cancel_id)
                if not cancel or cancel.request != request:
                    raise LedgerError("not_found", "unknown cancellation for this job")
                result["cancel_state"] = (
                    "refused"
                    if cancel.state == "pending"
                    and cancel.expires_at
                    and cancel.expires_at <= uow.now()
                    else cancel.state
                )
            return result

        return await self._writer.submit(read)

    async def evidence_status(self, role: str, work_item: str) -> dict[str, Any]:
        policy = self._catalog.evidence
        if not policy:
            raise LedgerError("unavailable", "evidence tracking is disabled")
        if role != "orchestrator":
            raise LedgerError("forbidden", "only the orchestrator may inspect work-item proof")
        validate_identity(work_item, "work_item")

        async def read(tx: Transaction) -> dict[str, Any]:
            uow = UnitOfWork(tx, self._catalog.events, self._clock, role=role)
            return await Evidence(uow, uow.evidence, policy).status(work_item)

        return await self._writer.submit(read)

    async def _refresh_evidence(self, uow: UnitOfWork) -> None:
        if policy := self._catalog.evidence:
            await Evidence(uow, uow.evidence, policy).refresh_recipients()

    def _train_queue(self, uow: UnitOfWork) -> TrainQueue:
        if not self.train_limits or not self.github_repository:
            raise LedgerError("unavailable", "train tracking is disabled")
        return TrainQueue(
            uow,
            uow.trains,
            self.github_repository,
            self.train_limits,
            self._catalog.delivery_routes,
        )

    async def train_submit(self, role: str, pins: TrainPins) -> Train:
        authorize_train(role)
        return await self.run("system", lambda uow: self._train_queue(uow).submit(role, pins))

    async def train_result(self, role: str, pins: TrainPins, result: TrainResult) -> Train:
        authorize_train(role)
        return await self.run(
            "system", lambda uow: self._train_queue(uow).record(role, pins, result)
        )

    async def train_status(
        self, role: str, offset: int = 0, candidate_sha: str | None = None
    ) -> dict[str, Any]:
        authorize_train(role)
        if not 0 <= offset <= 2**63 - 1:
            raise LedgerError("invalid", "offset must be nonnegative")

        async def read(uow: UnitOfWork) -> dict[str, Any]:
            queue = self._train_queue(uow)
            if candidate_sha is not None:
                if offset or not valid_git_sha(candidate_sha):
                    raise LedgerError("invalid", "provide one candidate SHA without an offset")
                train = await queue.store.get(queue.repo, candidate_sha)
                if train is None:
                    raise LedgerError("not_found", "unknown candidate SHA")
                return asdict(train)
            active = await queue.store.active(queue.repo)
            waiting = await queue.store.waiting(queue.repo)
            return {
                "active": [t.pins.candidate_sha for t in active[offset : offset + 32]],
                "waiting": list(waiting[offset : offset + 32]),
                "next_offset": offset + 32
                if max(len(active), len(waiting)) > offset + 32
                else None,
            }

        return await self.run("system", read)

    async def train_gate(
        self, role: str, pins: TrainPins, *, fixture: FixtureTrainQueue | None = None
    ) -> TrainVerdict:
        authorize_train(role)
        confirm = self.confirm_merge_gate
        confirmed: dict[int, GateSnapshot] = {}

        async def judge(uow: UnitOfWork, *, final: bool) -> TrainVerdict:
            queue = self._train_queue(uow)
            verdict = await queue.gate(
                role,
                pins,
                self.merge_gate_policy,
                availability=self.gate_availability,
                confirmed=confirmed if final and confirm is not None else None,
                fixture=fixture if final else None,
            )
            if final and verdict.verdict == "MERGE":
                await queue.verify(pins)
            return verdict

        if confirm is not None:
            local = await self.run("system", partial(judge, final=False))
            if local.verdict != "MERGE":
                return local
            # Use the same host-bound, budgeted reader as the single-PR gate.
            # Never hold the project transaction over a network call.
            for member in pins.members:
                snapshot = await self._store.read_merge_gate(self.github_repository, member.pr)
                fresh = await confirm(snapshot)
                if fresh is None:
                    break
                confirmed[member.pr] = fresh
        return await self.run("system", partial(judge, final=True))

    async def set_conflict_candidate(self, candidate: Candidate | None) -> None:
        """Publish the queue builder's ordered pins, or withdraw its candidate."""
        if self.train_limits:
            raise LedgerError("conflict", "the train queue owns conflict candidates")
        if self._conflicts:
            await self.run(
                "system",
                partial(
                    set_candidate, repo=self._conflicts.repo, candidate=candidate, withdraw=True
                ),
            )

    async def refresh_conflicts(self) -> bool:
        if not self._conflicts or self._first_walk_open:
            return False
        return await self._conflicts.refresh(self)

    async def follow_conflicts(self) -> None:
        while True:
            busy = await self.refresh_conflicts()
            await asyncio.sleep(0.1 if busy else 5)

    def _publish_claim_branches(self, branches: set[str] | None) -> None:
        # WakeQueue shares this set. The writer publishes only committed mappings
        # before waking waiters, including when the requesting client disconnected.
        if branches is not None:
            self.claim_branches.clear()
            self.claim_branches.update(branches)

    async def observe_claims(self, reads: list[BranchObservation]) -> None:
        if not (policy := self.claim_policy):
            return

        async def record(uow: UnitOfWork) -> None:
            state = await uow.activity.claim_evidence(policy.repository)
            for read in reads:
                if read.repository != policy.repository:
                    raise LedgerError("invalid", "wrong claim repository")
                prior = state.branches.get(read.branch, BranchActivity())
                current = prior.observe(read, fresh_for=policy.fresh_for)
                if current != prior:
                    await uow.activity.save_branch_activity(current)
                    state.branches[read.branch] = current
                    if current.quiet_since != prior.quiet_since:
                        uow.activity_changed = True

        await self.run("system", record)

    async def initialize_overlaps(self) -> None:
        """Materialize conflicts from facts already stored before the daemon opened."""

        async def restore(uow: UnitOfWork) -> None:
            if evidence := self._catalog.evidence:
                await Evidence(uow, uow.evidence, evidence).reconcile()
            else:
                for kind in EVIDENCE_ITEMS:
                    for subject in await uow.active_item_subjects(kind.name):
                        await uow.clear_state_item(kind, subject)
            if WORKER_STOPPED.name in self._catalog.items and uow.supports_pickup:
                await monitor_lanes(uow)
            if self.claim_policy:
                uow.activity_changed = True
            elif RELEASE_PROPOSAL.name in self._catalog.items:
                for subject in await uow.active_item_subjects(RELEASE_PROPOSAL.name):
                    await uow.clear_item(RELEASE_PROPOSAL.name, subject)
            await reconcile_staged_holds(uow)
            if self.train_limits and self.github_repository:
                uow.trains_changed = True
                # Tracking may have been disabled during the previous session.
                # Remove old offers even if the controller defers its first refresh.
                for offer in await uow.active_items(MERGE_READY):
                    if await uow.trains.tracked(self.github_repository, offer.context["number"]):
                        await uow.clear_item(MERGE_READY, offer.subject_ref)
            if self._conflicts:
                if self.train_limits:
                    # Heads and the tip can move with the mirror off, even if the
                    # train feed is identical. Reconcile after publishing that feed.
                    uow.invalidate_conflicts()
                else:
                    await set_candidate(uow, self._conflicts.repo, None)
            else:
                for subject in await uow.active_item_subjects(WARNING):
                    await uow.clear_item(WARNING, subject)
                for subject in await uow.active_item_subjects(REMERGE):
                    await uow.retire_item(REMERGE, subject)
            if self.github_repository is None:
                for kind in (PR_CLAIM_OVERLAP, TICKET_TREE_MOVE):
                    await sync_items(uow, kind, {})
            else:
                uow.pull_overlaps_changed()

        await self.run("system", restore)

    async def stop(self) -> None:
        """Finish the queued inputs and stop the writer; later inputs fail ``unavailable``."""
        self.stop_waiting()
        await self._writer.stop()

    def gate_availability(self, snapshot: GateSnapshot) -> GateSnapshot:
        return replace(snapshot, github_unavailable=self.github_error is not None)

    def _scale_ready(self, snapshot: GateSnapshot) -> bool:
        return (
            not self.scale_refreshing
            and self.scale_confirmed is not None
            and self.scale_confirmed(snapshot)
        )

    async def set_github_error(self, error: str | None) -> None:
        changed = self.github_error != error
        self.github_error = error
        self._github_error_revision += 1
        repository = self.github_repository
        if repository is None:
            if changed:
                await self.refresh_merge_controller()
            return

        marker = self._snapshot_health_cursor(error, format_time(self._clock.now()))
        if changed and self._live_merge_controller:

            async def publish(uow: UnitOfWork) -> None:
                await uow.save_fetch_cursor(repository, SNAPSHOT_HEALTH, marker)
                # Until the first walk finishes its pages are only partly projected; its final
                # page and the recovery commit do the one reconcile.
                if await uow.fetch_cursor(repository, PULL_REQUESTS) is not None:
                    uow.all_merge_pulls = True

            publication = self._enqueue_work("system", publish)
        else:

            async def publish_silently(tx: Transaction) -> None:
                previous = await tx.fetch_cursor(repository, SNAPSHOT_HEALTH)
                if previous is None or previous.watermark != marker.watermark:
                    await tx.save_fetch_cursor(repository, SNAPSHOT_HEALTH, marker)

            publication = self._writer.enqueue(publish_silently, notify=False)

        # Health is already fail-closed. Publish that accepted observation
        # even if its caller stops waiting behind another writer input.
        publication.add_done_callback(_consume_write_failure)
        await asyncio.shield(publication)

    def _snapshot_health_cursor(self, error: str | None, as_of: str) -> FetchCursor:
        status = "-" if error is None else "+" + error
        return FetchCursor(self._github_snapshot_epoch + status, as_of, 1)

    async def commit_github_pull_poll(
        self,
        repository: str,
        baseline: FetchCursor | None,
        pulls: tuple[ObservedPull, ...],
        as_of: str,
        *,
        keep_generation: bool = False,
    ) -> bool:
        async def apply(uow: UnitOfWork, merges: frozenset[HeadMove]) -> bool:
            if keep_generation:
                return await apply_pull_poll(
                    uow, repository, baseline, pulls, as_of, merges=merges, keep_generation=True
                )
            return await apply_pull_poll(uow, repository, baseline, pulls, as_of, merges=merges)

        return await self._commit_pull_observation(
            apply,
            repository,
            pulls,
            as_of,
            saves_cursor=True,
        )

    async def commit_github_pull_read(
        self, repository: str, pull: ObservedPull, as_of: str
    ) -> bool:
        """Project one pull request read by number, leaving the list walk's cursors alone."""

        async def apply(uow: UnitOfWork, merges: frozenset[HeadMove]) -> bool:
            await apply_pull_read(uow, repository, pull, as_of, merges=merges)
            return True

        return await self._commit_pull_observation(
            apply, repository, (pull,), as_of, saves_cursor=False
        )

    async def commit_github_pull_page(
        self,
        repository: str,
        expected: FetchCursor | None,
        pulls: tuple[ObservedPull, ...],
        as_of: str,
        *,
        first: bool,
        final: bool,
        progress: PullBackfill | None,
        cursor: FetchCursor | None,
    ) -> bool:
        """Commit one page of a full walk; ``cursor`` is saved with it when it is not None.

        The first walk raises no next items until its final page, and that transaction records
        one change for all of them, so a waiting client wakes once rather than once per item.
        """

        async def commit_page(uow: UnitOfWork, merges: frozenset[HeadMove]) -> bool:
            if first:
                self._first_walk_open = not final
            if first and final:
                uow.quiet_items()
                uow.pull_overlaps_changed()
                uow.all_merge_pulls = True
            return await apply_pull_page(
                uow,
                repository,
                expected,
                pulls,
                as_of,
                initial=first,
                cursor=cursor,
                progress=progress,
                merges=merges,
            )

        return await self._commit_pull_observation(
            commit_page,
            repository,
            pulls,
            as_of,
            saves_cursor=cursor is not None,
            quiet_refresh=first,
        )

    async def _first_walk_deferring(self, uow: UnitOfWork) -> bool:
        """True while the initial projection is incomplete; clears a flag the cursor outlived."""
        if (
            self._first_walk_open
            and self.github_repository is not None
            and await uow.fetch_cursor(self.github_repository, PULL_REQUESTS) is not None
        ):
            self._first_walk_open = False  # the final page, or another commit, saved the cursor
        return self._first_walk_open

    async def clear_github_pull_backfill(self, repository: str) -> None:
        """Drop the progress marker of a walk that ended without finishing."""

        async def clear(uow: UnitOfWork) -> None:
            await save_pull_backfill(uow, repository, None, format_time(uow.now()))

        await self.run("system", clear)

    async def lane_archive_preview(self, role: str, lanes: list[str]) -> list[dict[str, Any]]:
        """Inspect a consistent snapshot without running command receipts or triggers."""
        if _check_role(role) != "orchestrator":
            raise LedgerError("forbidden", "only the orchestrator may preview settlement")
        if not isinstance(lanes, list) or not lanes:  # pyright: ignore[reportUnnecessaryIsInstance]
            raise LedgerError("invalid", "lanes must be a non-empty list of lane IDs")
        if len(lanes) > _MAX_ARCHIVE_PREVIEW:
            raise LedgerError("invalid", f"preview accepts at most {_MAX_ARCHIVE_PREVIEW} lane IDs")
        for lane in lanes:
            if not isinstance(lane, str) or not lane.strip():  # pyright: ignore[reportUnnecessaryIsInstance]
                raise LedgerError("invalid", "each lane must be a non-empty string")
        targets = tuple(lanes)

        async def preview(tx: Transaction) -> list[dict[str, Any]]:
            uow = UnitOfWork(tx, self._catalog.events, self._clock, role=role)
            repository = self.github_repository
            open_pulls = await uow.open_pulls(repository) if repository is not None else ()
            rows: dict[str, dict[str, Any]] = {}
            for lane in dict.fromkeys(targets):
                try:
                    _, steps = await settlement_candidates(uow, lane, repository, open_pulls)
                except LedgerError as exc:
                    rows[lane] = {"lane": lane, "error": {"code": exc.code, "message": exc.message}}
                else:
                    rows[lane] = {"lane": lane, "steps": [step.render() for step in steps]}
            return [rows[lane] for lane in targets]

        return await self._writer.enqueue(preview, notify=False)

    async def _confirmed_head_merges(
        self, repository: str, pulls: tuple[ObservedPull, ...], *, superseded: str | None = None
    ) -> frozenset[HeadMove]:
        """The moved checklist heads GitHub confirms only merge the default branch.

        The lanes are read in their own writer input and GitHub is asked after it, so no read
        holds a transaction. A move that cannot be confirmed is left out.
        """
        read = self.read_head_merge
        if read is None or not pulls:
            return frozenset()

        async def find(tx: Transaction) -> tuple[HeadMove, ...]:
            uow = UnitOfWork(tx, self._catalog.events, self._clock, role="system")
            return await moved_checklist_heads(uow, repository, pulls, superseded=superseded)

        async def confirm(move: HeadMove) -> HeadMove | None:
            try:
                if await read(move.before, move.after):
                    return move
            except ReadInterrupted:
                raise  # a stopped read commits nothing: the stop reaches its caller
            except Exception:  # unreadable, so it counts as any other change
                return None
            return None

        moves = await self._writer.enqueue(find, notify=False)
        confirmed = await asyncio.gather(*(confirm(move) for move in moves))
        return frozenset(move for move in confirmed if move is not None)

    async def _commit_pull_observation(
        self,
        apply: Callable[[UnitOfWork, frozenset[HeadMove]], Awaitable[bool]],
        repository: str,
        pulls: tuple[ObservedPull, ...],
        as_of: str,
        *,
        saves_cursor: bool,
        quiet_refresh: bool = False,
    ) -> bool:
        # Taken before the head reads: a rate limit one of them records outlives this commit.
        error_revision = self._github_error_revision
        merges = await self._confirmed_head_merges(repository, pulls)
        refresh: asyncio.Future[None] | None = None

        async def commit_observation(uow: UnitOfWork) -> bool:
            committed = await apply(uow, merges)
            # An error reported since the revision was taken keeps its health marker.
            if committed and saves_cursor and self._github_error_revision == error_revision:
                await uow.save_fetch_cursor(
                    repository, SNAPSHOT_HEALTH, self._snapshot_health_cursor(None, as_of)
                )
            return committed

        def publish(committed: bool) -> None:
            nonlocal refresh
            if (
                not committed
                or not saves_cursor
                or self.github_error is None
                or self._github_error_revision != error_revision
            ):
                return
            self.github_error = None
            if self._live_merge_controller and self._writer.running:
                refresh = self._enqueue_work(
                    "system",
                    self._mark_all_merge_pulls_quietly
                    if quiet_refresh
                    else self._mark_all_merge_pulls,
                )
                # A canceled active poll still commits and queues its refresh.
                refresh.add_done_callback(_consume_write_failure)

        committed = await self.run("system", commit_observation, after_commit=publish)
        if refresh is not None:
            await asyncio.shield(refresh)
        return committed

    @staticmethod
    async def _mark_all_merge_pulls(uow: UnitOfWork) -> None:
        uow.all_merge_pulls = True

    @staticmethod
    async def _mark_all_merge_pulls_quietly(uow: UnitOfWork) -> None:
        uow.quiet_items()
        uow.all_merge_pulls = True

    async def refresh_merge_controller(self) -> None:
        if self._live_merge_controller:
            await self.run("system", self._mark_all_merge_pulls)

    async def _refresh_trains(self, uow: UnitOfWork) -> None:
        if uow.trains_changed and uow.train_repository:
            await self._train_queue(uow).reconcile()
            if self._conflicts:
                await uow.publish_train_candidates(uow.train_repository)

    async def _refresh_merge_controller(self, uow: UnitOfWork) -> None:
        deferred = self.scale_refreshing or await self._first_walk_deferring(uow)
        if (
            self._live_merge_controller
            and self.github_repository is not None
            and (
                uow.merge_observations
                if deferred
                else (
                    uow.all_merge_pulls
                    or uow.merge_pull_numbers
                    or uow.merge_check_heads
                    or uow.merge_observations
                )
            )
        ):
            clerk = await self._merge_clerk() if self._merge_clerk is not None else False
            await reconcile_merge_controller(
                uow,
                self.github_repository,
                self.merge_gate_policy,
                github_unavailable=self.github_error is not None,
                clerk=clerk,
                stage_fixture_merges=self._fixture_merge_enabled,
                branch_updates=self._fixture_branch_updates,
                observations_only=deferred,
                delivery_routes=self._catalog.delivery_routes,
                shared_workers=self._catalog.shared_workers,
            )

    async def _evaluate_triggers(self, tx: Transaction) -> None:
        if (leaves := self._catalog.trigger_leaves) is not None:
            uow = UnitOfWork(
                tx,
                self._catalog.events,
                self._clock,
                role="system",
                items=self._catalog.items,
                search=self._search,
            )
            await leaves.evaluate_open(uow)

    async def run[T](
        self,
        role: str,
        work: Callable[[UnitOfWork], Awaitable[T]],
        *,
        after_commit: Callable[[T], None] | None = None,
    ) -> T:
        """Run ``work`` as one input in one transaction; its appends are checked as ``role``."""
        return await self._enqueue_work(role, work, after_commit=after_commit)

    def _enqueue_work[T](
        self,
        role: str,
        work: Callable[[UnitOfWork], Awaitable[T]],
        *,
        after_commit: Callable[[T], None] | None = None,
    ) -> asyncio.Future[T]:
        if _check_role(role) == OBSERVER:
            raise LedgerError("forbidden", "role 'observer' may not write to the ledger")

        branches: set[str] | None = None

        def publish(result: T) -> None:
            self._publish_claim_branches(branches)
            if after_commit is not None:
                after_commit(result)

        async def in_transaction(tx: Transaction) -> T:
            nonlocal branches
            uow = UnitOfWork(
                tx,
                self._catalog.events,
                self._clock,
                role=role,
                items=self._catalog.items,
                search=self._search,
                conflict_repository=self._conflicts.repo if self._conflicts else None,
                job_settings=self._job_settings,
                pickup=self._catalog.pickup,
                hold_routing=self._hold_routing,
                claim_policy=self.claim_policy,
                activity_repository=self.github_repository,
                train_repository=self.github_repository if self.train_limits else None,
            )
            result = await work(uow)
            await self._refresh_trains(uow)
            branches = await uow.refresh_claims(self._catalog.workers)
            await self._refresh_evidence(uow)
            await uow.refresh_conflicts()
            await uow.refresh_overlaps(
                self.github_repository,
                self._github_tree_path,
                defer_pulls=await self._first_walk_deferring(uow),
            )
            await self._refresh_merge_controller(uow)
            await uow.refresh_asks(
                self.github_repository,
                self._human_login,
                self._ask_stale_days,
                references=self._catalog.decision_log_enabled,
            )
            await self._evaluate_triggers(tx)
            await uow.flush_item_changes()
            return result

        return self._writer.enqueue(in_transaction, after_commit=publish)

    async def _session_scope(
        self, uow: UnitOfWork, role: str, checkout: SessionCheckout | None
    ) -> SessionScope | None:
        return await session_scope(
            uow,
            role,
            checkout,
            shared=self._catalog.shared_workers,
            repository=self.github_repository,
        )

    async def ingest(
        self,
        role: str,
        report: SessionEvent,
        *,
        item: str | None = None,
        lane: str | None = None,
        session_worker: str | None = None,
        checkout: SessionCheckout | None = None,
    ) -> AppendResult:
        """Record a Claude report as ``role``, on the lane a scoped session is bound to."""

        async def record(uow: UnitOfWork) -> AppendResult:
            scope = await self._session_scope(uow, role, checkout)
            result = await record_claude(
                uow, report, lane=lane, session_worker=session_worker, scope=scope, item=item
            )
            if result.created and item is not None:
                assert result.event.lane_id is not None
                await record_item_activity(uow, result.event, result.event.lane_id, item)
                uow.assignment_lanes.add(result.event.lane_id)
            return result

        return await self.run(role, record)

    async def append(self, role: str, event: NewEvent) -> AppendResult:
        """Append one event as ``role``. A duplicate returns the stored event, ``created=False``."""
        _check_role(role)
        self._catalog.events.validate_identity(role, event)  # refuse before queueing
        return await self.run(role, lambda uow: uow.append(event))

    async def execute(
        self,
        role: str,
        command: str,
        request_id: str,
        args: dict[str, Any],
        *,
        checkout: SessionCheckout | None = None,
    ) -> CommandResult:
        """Run a mutating command once per ``(role, command, request_id)``.

        The first call runs the handler and records a ``core.<command>`` event with its arguments
        and result in the same transaction. A retry returns that result and runs nothing.
        A failed handler leaves nothing behind and the error reaches the caller. ``checkout``
        is what the caller's session reported; it can narrow what the role may act on.
        """
        family = _check_role(role)
        registered = self._catalog.commands.get(command)
        if registered is None:
            raise LedgerError("invalid", f"unknown command {command!r}")
        rule = self._catalog.writer_rules.rule_for(command, family)
        if rule is None:
            raise LedgerError("forbidden", f"role {role!r} may not execute {command}")
        if family == "drain" and not self._drain_enabled:
            raise LedgerError("forbidden", "no drain session is configured for this project")
        if not isinstance(request_id, str) or not request_id:  # pyright: ignore[reportUnnecessaryIsInstance]
            raise LedgerError("invalid", f"{command}: request_id must be a non-empty string")
        if not isinstance(args, dict):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise LedgerError("invalid", f"{command}: args must be an object")
        if command.startswith("remote_job_"):
            validate_job_key(request_id)
        # One snapshot is validated, copied to the handler and recorded in the receipt, so a caller
        # mutating its dict while the handler runs changes none of the three.
        try:
            # An overdeep trigger can still replay an existing receipt without copying its body.
            snapshot = (
                None
                if command == "trigger" and trigger_snapshot_is_too_deep(args)
                else copy.deepcopy(args)
            )
        except RecursionError:
            raise LedgerError("invalid", f"{command}: arguments are nested too deeply") from None
        definition: Requirements | None = None
        kind = command_kind(command)
        upstream_id = f"{role}:{request_id}"
        branches: set[str] | None = None

        def publish(_: CommandResult | None) -> None:
            self._publish_claim_branches(branches)

        async def in_transaction(
            tx: Transaction,
            *,
            check_only: bool = False,
            prepare: Callable[[UnitOfWork], Awaitable[None]] | None = None,
        ) -> CommandResult | None:
            nonlocal branches
            uow = UnitOfWork(
                tx,
                self._catalog.events,
                self._clock,
                role=role,
                append_role=COMMAND_APPENDER,
                items=self._catalog.items,
                search=self._search,
                conflict_repository=self._conflicts.repo if self._conflicts else None,
                job_settings=self._job_settings,
                pickup=self._catalog.pickup,
                hold_routing=self._hold_routing,
                claim_policy=self.claim_policy,
                activity_repository=self.github_repository,
                train_repository=self.github_repository if self.train_limits else None,
            )
            recorded = await uow.find_event("core", kind, upstream_id)
            receipt = recorded.fields if recorded is not None else None
            if receipt is None and registered.record_if is not None:
                receipt = await tx.find_noop_receipt(command, upstream_id)
            # A retry can supply different arguments. Authorize the actual target of the
            # receipt, so new arguments cannot make a previous target visible.
            target: dict[str, Any]
            if receipt is None:
                if snapshot is None:
                    raise LedgerError("invalid", f"{command}: arguments are nested too deeply")
                target = snapshot
                try:
                    validate_fields(registered.args, target, command)
                except RecursionError:
                    raise LedgerError(
                        "invalid", f"{command}: arguments are nested too deeply"
                    ) from None
            else:
                target = receipt["args"]
            if rule.owns is not None:
                # Judged in this transaction, so the lanes it reads are the ones written.
                scope = await self._session_scope(uow, role, checkout)
                view = OwnershipView(
                    role, uow.find_event, uow.find_item, uow.find_lane, uow.find_budget, scope
                )
                try:
                    owned = await rule.owns(view, copy.deepcopy(target))
                except LedgerError as exc:
                    if receipt is None or scope is None or scope.lane is None:
                        raise
                    raise LedgerError(
                        exc.code,
                        f"{exc.message}; this request_id already has a result for another "
                        "target, so send a new request_id",
                    ) from None
                if not owned:
                    raise LedgerError(
                        "forbidden", f"role {role!r} does not own the target of {command}"
                    )
            if receipt is not None:
                if (
                    command in ("ask", "decide")
                    and snapshot is not None
                    and ("reference" in snapshot or "reference" in target)
                ):
                    if not self._catalog.decision_log_enabled:
                        raise LedgerError(
                            "unavailable", "the project has no decision_log configured"
                        )
                    # Reject mixed and mistyped replays, including False compared with 0.
                    reference_fields("ask" if command == "ask" else "decision", snapshot)
                    if target != snapshot:
                        raise LedgerError(
                            "conflict", "request_id already used for different arguments"
                        )
                if (
                    command.startswith(("evidence_", "remote_job_"))
                    or command in ("pickup", "worker_status", "urgent_send")
                ) and target != snapshot:
                    raise LedgerError("conflict", "request_id already used for different arguments")
                if command == "remote_job_request" and uow.jobs:
                    await uow.jobs.status(target["lane"], target["request"])
                if command in ("remote_job_start", "remote_job_dispatch_cancel"):
                    # A lost response requires worker reconciliation, never a second grant.
                    return CommandResult({"dispatch": None}, True)
                if command == "lane_start":
                    # Replay the assignment, but advice describes the current pins.
                    assignment = dict(receipt["result"])
                    assignment.pop("textual_conflicts", None)
                    if self._conflicts and (
                        warning := await uow.active_item(WARNING, f"lane:{target['lane']}")
                    ):
                        assignment["textual_conflicts"] = warning.context["comparisons"]
                    return CommandResult(assignment, True)
                if command in ("bridge_lease", "outbox_lease"):
                    replay = await replay_lease(
                        uow,
                        receipt["result"],
                        requested_board=snapshot.get("board") if snapshot else None,
                    )
                    return CommandResult(replay, True)
                return CommandResult(receipt["result"], True)
            if check_only:
                return None
            if prepare is not None:
                await prepare(uow)
            uow.evidence_definition = definition
            result = await registered.handler(uow, copy.deepcopy(target))
            if not isinstance(result, dict) or not is_json(result):  # pyright: ignore[reportUnnecessaryIsInstance]
                raise TypeError(f"command {command!r} must return a JSON object")
            await self._refresh_trains(uow)
            await uow.refresh_conflicts()
            await uow.refresh_overlaps(
                self.github_repository,
                self._github_tree_path,
                defer_pulls=await self._first_walk_deferring(uow),
            )
            await uow.refresh_asks(
                self.github_repository,
                self._human_login,
                self._ask_stale_days,
                references=self._catalog.decision_log_enabled,
            )
            if registered.record_if is not None and not registered.record_if(result):
                await tx.insert_noop_receipt(
                    command, upstream_id, {"args": target, "result": result}
                )
            else:
                receipt_event = await uow.append(
                    NewEvent(
                        source="core",
                        kind=kind,
                        upstream_id=upstream_id,
                        fields={
                            "role": role,
                            "request_id": request_id,
                            "args": copy.deepcopy(target),
                            "result": result,
                        },
                        lane_id=target["lane"] if registered.lane_scoped else None,
                    )
                )
                if uow.pickup and command == "urgent_send":
                    pickup = await enqueue_urgent(
                        uow, receipt_event.event, routes=uow.pickup.routes, board=uow.pickup.board
                    )
                    await uow.pickups.save_pickup(pickup)
                if uow.pickup and command == "lane_start" and uow.pickup.policy.heartbeat:
                    await uow.pickups.save_monitor(
                        LaneMonitor(target["lane"], target["worker"], uow.now())
                    )
                if command in ("lane_update", "claim") and "item" in target:
                    uow.assignment_lanes.add(target["lane"])
                if command == "lane_update" and "item" in target:
                    await record_item_activity(
                        uow, receipt_event.event, target["lane"], target["item"]
                    )
            branches = await uow.refresh_claims(self._catalog.workers)
            await self._refresh_evidence(uow)
            await self._refresh_merge_controller(uow)
            await self._evaluate_triggers(tx)
            return CommandResult(result, False)

        if registered.preflight is not None or command == "evidence_sync":
            replay = await self._writer.submit(partial(in_transaction, check_only=True))
            if replay is not None:
                return replay
            assert snapshot is not None
            try:
                if command == "evidence_sync":
                    if self.evidence_source is None:
                        raise LedgerError("unavailable", "a work-item source is not configured")
                    definition = await read_requirements(
                        self.evidence_source, snapshot["work_item"]
                    )
                else:
                    assert registered.preflight is not None
                    await registered.preflight(copy.deepcopy(snapshot))
            except LedgerError:
                # A concurrent request may have committed this receipt during preflight.
                replay = await self._writer.submit(partial(in_transaction, check_only=True))
                if replay is None:
                    raise
                return replay
        try:
            committed = await self._writer.enqueue(in_transaction, after_commit=publish)
        except CheckBranches as check:
            # Authorization and replay precede the network read. Persist activity even if
            # the second authorization or the final evidence check refuses the release.
            reads = (
                await self.read_claim_branches(check.branches) if self.read_claim_branches else []
            )
            if reads:
                await self.observe_claims(reads)

            async def checked(uow: UnitOfWork) -> None:
                uow.claim_reads = {read.branch: read for read in reads}

            committed = await self._writer.enqueue(
                partial(in_transaction, prepare=checked), after_commit=publish
            )
        except (HeadNotProjected, MergeNotProjected) as refusal:
            try:
                projection = await (
                    self._read_unprojected_head(refusal)
                    if isinstance(refusal, HeadNotProjected)
                    else self._read_unprojected_merge(refusal)
                )
            except LedgerError:
                # A concurrent request may have committed this receipt during the read.
                replay = await self._writer.submit(partial(in_transaction, check_only=True))
                if replay is None:
                    raise
                return replay
            try:
                # The read row and the command commit together, so a refusal leaves neither.
                committed = await self._writer.enqueue(
                    partial(in_transaction, prepare=projection), after_commit=publish
                )
            except ProjectionRefusal:
                # What the second run saw includes the rolled-back row.
                moved = (
                    "; GitHub reports it merged, but a poll changed the PR's row during the read, "
                    "so retry"
                    if isinstance(refusal, MergeNotProjected)
                    else ""
                )
                raise LedgerError("conflict", refusal.message + moved) from None
        assert committed is not None
        return committed

    async def _read_unprojected_head(
        self, refusal: HeadNotProjected
    ) -> Callable[[UnitOfWork], Awaitable[None]]:
        """Read the PR the projection lacks; return how to project it, or raise the refusal.

        Only a fresh read showing the PR open, from the repository, on the lane's branch or one
        its pattern matches, and at the given head confirms it. The refusal says nothing a read
        did not show.
        """
        read = self.read_open_pull
        pull = None
        if read is not None:
            with suppress(Exception):  # no answer, so the refusal stays as it is
                pull = await read(refusal.pr, refusal.given)
        if pull is not None and refusal.mismatch and pull.head_sha != refusal.given:
            raise LedgerError(
                "conflict",
                f"{refusal.message}; GitHub's head for the PR is {pull.head_sha}, "
                "so the given head is not its head",
            )
        if pull is None or (pull.state, pull.number, pull.head_repository, pull.head_sha) != (
            "open",
            refusal.pr,
            refusal.repository,
            refusal.given,
        ):
            raise LedgerError("conflict", refusal.message)
        if pull.branch != refusal.branch and (
            refusal.branch_pattern is None or not fnmatchcase(pull.branch, refusal.branch_pattern)
        ):
            rule = f"the lane's branch {refusal.branch}"
            if refusal.branch_pattern is not None:
                rule += f" or its pattern {refusal.branch_pattern}"
            raise LedgerError(
                "conflict",
                f"{refusal.message}; GitHub has PR #{refusal.pr} on branch {pull.branch}, which is "
                f"not {rule}",
            )
        as_of = format_time(self._clock.now())
        merges = await self._confirmed_head_merges(
            refusal.repository, (pull,), superseded=refusal.supersedes
        )

        async def project(uow: UnitOfWork) -> None:
            held = await uow.pull_request(refusal.repository, refusal.pr)
            if (held.version if held is not None else None) != refusal.version:
                return  # a poll moved the row while GitHub was read, so what it holds stands
            if refusal.supersedes is not None:  # replaced by this call, so no dropped item
                await invalidate_checklist(uow, await uow.find_checklist(refusal.supersedes))
            await apply_pull_read(uow, refusal.repository, pull, as_of, merges=merges)

        return project

    async def _read_unprojected_merge(
        self, refusal: MergeNotProjected
    ) -> Callable[[UnitOfWork], Awaitable[None]]:
        """Read the PR whose merge the projection has not seen; return how to project it.

        Only a fresh read showing the PR merged, from the repository, on the checklist's branch
        and at its head confirms the merge. The row goes through the poll's own projection, so
        the checklist activates as the next poll would activate it.
        """
        read = self.read_pull
        pull = None
        if read is not None:
            with suppress(Exception):  # no answer, so nothing is confirmed
                pull = await read(refusal.pr, refusal.head)
        if pull is None:
            raise LedgerError(
                "conflict", f"{refusal.message}; the merge could not be confirmed with GitHub"
            )
        if pull.state != "merged":
            raise LedgerError(
                "conflict",
                f"{refusal.message}; GitHub reports PR #{refusal.pr} {pull.state}, not merged",
            )
        found = (pull.number, pull.head_repository, pull.branch, pull.head_sha)
        wanted = (refusal.pr, refusal.repository, refusal.branch, refusal.head)
        if found != wanted:
            names = ("number", "head repository", "branch", "head")
            differs = "; ".join(
                f"{name} {got}, not the checklist's {want}"
                for name, got, want in zip(names, found, wanted, strict=True)
                if got != want
            )
            raise LedgerError(
                "conflict",
                f"{refusal.message}; GitHub reports PR #{refusal.pr} merged with {differs}",
            )
        as_of = format_time(self._clock.now())

        async def project(uow: UnitOfWork) -> None:
            held = await uow.pull_request(refusal.repository, refusal.pr)
            if (held.version if held is not None else None) != refusal.version:
                return  # a poll moved the row while GitHub was read, so what it holds stands
            await apply_pull_read(uow, refusal.repository, pull, as_of)
            uow.merge_confirmed_live = refusal.pr

        return project

    async def head_seq(self) -> int:
        """The last allocated ``seq``. Reads committed state, not through the writer."""
        return await self._store.head_seq()

    async def events_after(self, seq: int, limit: int = 100) -> list[Event]:
        """Committed events above ``seq``, ascending."""
        return await self._store.events_after(seq, limit)

    async def budget_status(self, role: str, run: str | None = None) -> list[dict[str, Any]]:
        """Return current committed budget rows, optionally for one run."""
        if _check_role(board_read_role(role)) != "orchestrator":
            raise LedgerError("forbidden", "only the orchestrator may read budgets")
        if run is not None:
            validate_identity(run, "run")
        return [budget.render() for budget in await self._store.read_budgets(run)]

    def stop_waiting(self) -> None:
        self._stopping.set()
        self.commit_signal.set()

    async def wait_for_item(
        self,
        role: str,
        cursor: int | None,
        seconds: float | None,
        progress: Callable[[float, float], Awaitable[None]],
    ) -> tuple[int, dict[str, Any] | None]:
        """Wait for the first change visible to the caller and return its resume cursor."""
        _check_role(role)
        if role == "drain" and not self._drain_enabled:
            raise LedgerError("forbidden", "no drain session is configured for this project")
        if cursor is not None and not 0 <= cursor <= 2**63 - 1:
            raise LedgerError("invalid", "cursor must be a nonnegative ledger sequence")
        if seconds is not None and (not math.isfinite(seconds) or seconds < 0):
            raise LedgerError("invalid", "timeout must be a nonnegative finite number")
        cap = float(self._wait_cap) if seconds is None else min(seconds, self._wait_cap)
        now = asyncio.get_running_loop().time
        started = now()
        until = started + cap
        position = await self.head_seq() if cursor is None else cursor
        interval = min(15, cap / 2)
        report_at = started
        with self.watchers.waiting(role):
            while True:
                if self._stopping.is_set():
                    raise LedgerError("unavailable", "the project is stopping")
                committed = self.commit_signal
                wake_at = until
                is_bridge = role == "bridge" and self._bridge_workers is not None
                if role == "drain" or is_bridge:
                    check_started = now()
                    moment = self._clock.now()
                    if is_bridge:
                        assert self._bridge_workers is not None
                        readiness = await self._store.bridge_readiness(
                            self._bridge_workers, format_time(moment)
                        )
                    else:
                        readiness = await self._store.outbox_readiness(format_time(moment))
                    head = readiness.head
                    change = None
                    # Pending work remains actionable when resuming from a saved cursor or
                    # after a lease expires. The wake contains no lease or delivery payload.
                    if readiness.ready_seq is not None:
                        kind = "bridge_ready" if is_bridge else "outbox_ready"
                        change = {"kind": kind, "seq": readiness.ready_seq}
                    if readiness.next_expiry is not None:
                        delay = datetime.fromisoformat(readiness.next_expiry) - moment
                        wake_at = min(until, check_started + delay.total_seconds())
                else:
                    head, change = await self._store.first_item_change(
                        board_read_role(role), position
                    )
                if position > head:
                    raise LedgerError("invalid", "cursor is ahead of the project ledger")
                if change is not None:
                    return max(position, int(change["seq"])), change
                # Advancing past invisible rows is safe because the read used one committed view.
                position = head
                current = now()
                if current >= until:
                    return position, None
                if current >= report_at:
                    await progress(current - started, cap)
                    report_at = current + interval
                try:
                    async with asyncio.timeout_at(min(wake_at, report_at)):
                        await committed.wait()
                except TimeoutError:
                    continue

    async def ready_work_items(self) -> tuple[WorkItem, ...]:
        return await self._store.ready_work_items()

    async def read_next(
        self, role: str, offset: int, limit: int, kind: str | None = None
    ) -> tuple[int, list[Item]]:
        """The role's open items in rank order; only items of ``kind`` when it is given, which
        must be a registered item kind."""
        if kind is not None and kind not in self._catalog.items:
            listed = ", ".join(sorted(self._catalog.items))
            raise LedgerError(
                "invalid", f"unknown item kind {kind!r}; the item kinds are: {listed}"
            )
        return await self._store.read_next(board_read_role(role), offset, limit, kind)

    async def read_open_item(self, role: str, item_id: str) -> Item | None:
        return await self._store.read_open_item(board_read_role(role), item_id)

    async def read_board(self, role: str) -> Board:
        return await self._store.read_board(board_read_role(role))

    async def snapshot_board(self, role: str) -> tuple[Board, GitHubSummary | None]:
        board, github, _, _ = await self.read_snapshot(role)
        return board, github

    def _refusal_cutoff(self) -> str:
        return format_time(self._clock.now() - REFUSAL_WINDOW)

    def waiting_for_github(self) -> bool:
        """Whether no poll has finished since this process started."""
        return self.github_error == _WAITING_FOR_GITHUB

    def set_github_hold(self, until: str | None) -> None:
        """Say the poller is held under its rate-limit floor until ``until``, or no longer."""
        self._github_hold_until = until

    def set_github_webhook_poll(self, at: str) -> None:
        """Say a poll woken by a webhook delivery started at ``at`` (kept for this process)."""
        self._github_webhook_poll_at = at

    def _aged(self, github: GitHubSummary | None) -> GitHubSummary | None:
        """Mark the summary with how old its reading is, a rate-limit hold and the last
        webhook-woken poll."""
        if github is None:
            return github
        age = None
        if github.as_of is not None:
            observed = observation_time(github.as_of)
            if observed is not None:
                age = max(0, int((self._clock.now() - observed).total_seconds()))
        holding = self._github_hold_until
        if holding is not None and holding <= format_time(self._clock.now()):
            holding = None
        return replace(
            github,
            age_seconds=age,
            holding_until=holding,
            last_webhook_poll_at=self._github_webhook_poll_at,
            capabilities=self.github_capabilities() if self.github_capabilities else None,
            poll=self.github_poll,
        )

    def _current_refusals(self, github: GitHubSummary | None) -> GitHubSummary | None:
        """Keep only refusals the poller re-observed recently; each entry's as_of is dropped."""
        github = self._aged(github)
        if github is None or not github.unreadable:
            return github
        cutoff = self._refusal_cutoff()
        current = tuple(
            {key: value for key, value in entry.items() if key != "as_of"}
            for entry in github.unreadable
            if entry["as_of"] >= cutoff
        )
        return replace(github, unreadable=current)

    async def snapshot_summary(
        self, role: str, *, checklist_lane: str | None = None
    ) -> tuple[Board, GitHubSummary | None, dict[str, int], int, str | None]:
        board, github, counts, claims, freeze, _ = await self._store.read_snapshot(
            board_read_role(role),
            self.github_repository,
            checklist_lane=checklist_lane,
            refusals_since=self._refusal_cutoff(),
        )
        return board, self._current_refusals(github), counts, claims, freeze

    async def snapshot_observation(
        self, role: str, *, checklist_lane: str | None = None
    ) -> tuple[Board, GitHubSummary | None, dict[str, int], int, str | None, str | None]:
        board, github, counts, claims, freeze, health = await self._store.read_snapshot(
            board_read_role(role),
            self.github_repository,
            checklist_lane=checklist_lane,
            include_github_health=True,
            refusals_since=self._refusal_cutoff(),
        )
        github = self._current_refusals(github)
        error = None
        if github is not None:
            error = _WAITING_FOR_GITHUB
            status = ""
            if health is not None and health.watermark.startswith(self._github_snapshot_epoch):
                status = health.watermark[len(self._github_snapshot_epoch) :]
            if status == "-" and github.as_of is not None:
                error = None
            elif status.startswith("+"):
                error = status[1:]
        return board, github, counts, claims, freeze, error

    async def snapshot_with_triggers(
        self, role: str
    ) -> tuple[Board, GitHubSummary | None, dict[str, int]]:
        board, github, trigger_counts, _ = await self.read_snapshot(role)
        return board, github, trigger_counts

    async def read_snapshot(
        self, role: str
    ) -> tuple[Board, GitHubSummary | None, dict[str, int], int]:
        board, github, counts, claims, _ = await self.snapshot_summary(role)
        return board, github, counts, claims

    async def read_claims(
        self, role: str, lane: str | None, offset: int, limit: int
    ) -> tuple[int, list[Claim]]:
        return await self._store.read_claims(board_read_role(role), lane, offset, limit)

    async def brief(
        self, role: str, work_item: str, worker: str, source: WorkItemSource | None
    ) -> str:
        if _check_role(role) not in self._catalog.read_roles.get(BRIEF, ()):
            raise LedgerError("forbidden", "only the orchestrator may read a lane brief")
        if worker not in self._catalog.workers:
            raise LedgerError("not_found", "configured worker not found")
        if not work_item or not work_item.isprintable() or not work_item.strip():
            raise LedgerError("invalid", "work_item must be a nonempty printable reference")
        if source is None:
            raise LedgerError("unavailable", "a work-item source is not configured")
        try:
            source_text = await source.body(work_item)
        except OSError, ValueError:
            raise LedgerError("unavailable", "the work-item source could not be read") from None
        if source_text is None:
            raise LedgerError("not_found", "work-item text not found in the configured source")
        lane, claims = await self._store.read_brief_claims(worker)
        return self._brief_settings.render(work_item, worker, source_text, lane, claims)

    async def read_pulls(
        self, role: str, state: str | None, offset: int, limit: int
    ) -> tuple[int, list[PullListing]]:
        if _check_role(board_read_role(role)) not in PULL_READERS:
            raise LedgerError("forbidden", "only the clerk and orchestrator may list pull requests")
        if state is not None and state not in PULL_STATES:
            raise LedgerError("invalid", "state must be open, closed or merged")
        if self.github_repository is None:
            raise LedgerError("unavailable", "no GitHub repository is configured")
        return await self._store.read_pulls(self.github_repository, state, offset, limit)

    async def read_job_log(
        self, role: str, job: int, *, checkout: SessionCheckout | None = None
    ) -> dict[str, Any]:
        """The kept log of one failing CI job.

        The clerk and orchestrator read the log of any job Plotroom kept: a red main run's, or a
        pull request's. A worker reads only the log of a failed job of the current head of a pull
        request it owns (see ``worker_ci``); a scoped session, only of its bound lane's.
        """
        family = _check_role(board_read_role(role))
        if family not in PULL_READERS and family != "worker":
            raise LedgerError("forbidden", "only the clerk, orchestrator and workers read job logs")
        if not 0 < job <= 2**63 - 1:
            raise LedgerError("invalid", "job must be a positive integer")
        if self.github_repository is None:
            raise LedgerError("unavailable", "no GitHub repository is configured")
        if family == "worker":
            read = await self._store.read_owned_job_log(
                self.github_repository,
                worker_slug(role),
                job,
                self._merge_gate_policy.ignore_checks,
                checkout=checkout,
                shared=self._catalog.shared_workers,
            )
            if not read.owned:
                raise LedgerError("forbidden", WORKER_CI_REFUSAL)
            kept = read.kept
        else:
            kept = await self._store.github_resource(self.github_repository, JOB_LOGS, str(job))
        if kept is None:
            raise LedgerError("not_found", "no log is kept for that job")
        return kept.attributes

    async def read_pull_ci(
        self, role: str, pr: int, *, checkout: SessionCheckout | None = None
    ) -> PullCi:
        """A PR's checks at its head; a worker gets only the PRs it owns, and a scoped session
        only its bound lane's."""
        family = _check_role(board_read_role(role))
        if family not in PULL_READERS and family != "worker":
            raise LedgerError("forbidden", "only the clerk, orchestrator and workers read CI state")
        if not 1 <= pr <= 2**63 - 1:
            raise LedgerError("invalid", "pr must be a positive SQLite integer")
        if self.github_repository is None:
            raise LedgerError("unavailable", "no GitHub repository is configured")
        ci = await self._store.read_pull_ci(
            self.github_repository,
            worker_slug(role) if family == "worker" else None,
            pr,
            self._merge_gate_policy.ignore_checks,
            checkout=checkout,
            shared=self._catalog.shared_workers,
        )
        if ci is None:
            if family == "worker":
                raise LedgerError("forbidden", WORKER_CI_REFUSAL)
            raise LedgerError("not_found", "pull request not found")
        return ci

    async def read_overlaps(
        self, role: str, lane: str | None, pr: int | None, offset: int, limit: int
    ) -> tuple[int, list[Item]]:
        return await self._store.read_overlaps(board_read_role(role), lane, pr, offset, limit)

    async def list_triggers(self, role: str, lane: str | None) -> list[dict[str, Any]]:
        if _check_role(board_read_role(role)) != "orchestrator":
            raise LedgerError("forbidden", "only the orchestrator may list triggers")
        return [trigger.render() for trigger in await self._store.list_triggers(lane)]

    async def merge_gate(
        self,
        role: str,
        pr: int,
        *,
        expected_head_sha: str | None = None,
        expected_main_sha: str | None = None,
        conflict_offset: int = 0,
    ) -> GateVerdict:
        if role == OBSERVER and (expected_head_sha is not None or expected_main_sha is not None):
            raise LedgerError("forbidden", "role 'observer' may only read the stored merge gate")
        if _check_role(board_read_role(role)) not in {"clerk", "orchestrator"}:
            raise LedgerError(
                "forbidden", "only the clerk and orchestrator may query the merge gate"
            )
        if not 1 <= pr <= 2**63 - 1:
            raise LedgerError("invalid", "pr must be a positive SQLite integer")

        if not 0 <= conflict_offset <= 2**63 - 1:
            raise LedgerError("invalid", "conflict_offset must be nonnegative")

        async def current() -> GateSnapshot:
            if self._train_reader:
                snapshot = await self._train_reader.read_merge_gate(
                    self.github_repository,
                    pr,
                    train_tracking=True,
                    conflict_offset=conflict_offset if self._conflicts else None,
                )
            elif self._conflicts:
                snapshot = await self._conflicts.store.read_merge_gate(
                    self.github_repository, pr, conflict_offset=conflict_offset
                )
            else:
                snapshot = await self._store.read_merge_gate(self.github_repository, pr)
            return self.gate_availability(snapshot)

        def judge(snapshot: GateSnapshot) -> GateVerdict:
            verdict = evaluate_gate(
                snapshot,
                self._merge_gate_policy,
                self._clock.now(),
                expected_head_sha=expected_head_sha,
                expected_main_sha=expected_main_sha,
            )

            if snapshot.textual_conflicts is not None:
                return AdvisedGateVerdict(
                    **vars(verdict), textual_conflicts=snapshot.textual_conflicts
                )
            return verdict

        def permits_confirmation(verdict: GateVerdict) -> bool:
            return verdict.verdict == "MERGE" or verdict.reasons == (MAIN_CI_READ_EXPIRED,)

        snapshot = await current()
        verdict = judge(snapshot)
        if (expected_head_sha is None and expected_main_sha is None) or not permits_confirmation(
            verdict
        ):
            return verdict
        confirm = self.confirm_merge_gate
        fresh = await confirm(snapshot) if confirm is not None else None
        if fresh is None:
            return judge(replace(snapshot, github_unavailable=True))

        # Local policy (freeze, branch ownership and availability) can change while reading.
        latest = await current()
        latest_verdict = judge(latest)
        if not permits_confirmation(latest_verdict):
            return latest_verdict
        if latest.pull != snapshot.pull and (
            latest.pull is None
            or snapshot.pull is None
            or replace(latest.pull, as_of=snapshot.pull.as_of) != snapshot.pull
        ):
            return judge(replace(latest, github_unavailable=True))
        # A poll can observe a different tip while its CI read is still pending.
        # Keep the live bundle together and refuse a conflict that could be newer.
        projected, live = latest.main, fresh.main
        if (
            projected != snapshot.main
            and projected is not None
            and live is not None
            and any(
                projected.attributes.get(key) != live.attributes.get(key)
                for key in ("branch", "head_sha")
            )
        ):
            projected_at = observation_time(projected.as_of)
            live_at = observation_time(live.as_of)
            if projected_at is None or live_at is None or projected_at >= live_at:
                return judge(replace(latest, github_unavailable=True))
        return judge(
            replace(
                fresh,
                train_member=latest.train_member,
                freeze_reason=latest.freeze_reason,
                lane=latest.lane,
                earlier_pull=latest.earlier_pull,
                ambiguous_lane=latest.ambiguous_lane,
                github_unavailable=latest.github_unavailable,
                detail_capacity_exceeded=latest.detail_capacity_exceeded,
                textual_conflicts=latest.textual_conflicts
                if projected is not None
                and live is not None
                and all(
                    projected.attributes.get(key) == live.attributes.get(key)
                    for key in ("branch", "head_sha")
                )
                else None,
            )
        )

    async def list_decisions(self, role: str, governs: str | None) -> list[dict[str, Any]]:
        page = await self.decision_page(role, governs)
        if "next_after" in page:
            raise LedgerError("invalid", "use decision_page to read a multi-page history")
        return page["decisions"]

    async def decision_page(
        self,
        role: str,
        governs: str | None,
        *,
        limit: int | None = None,
        after: str | None = None,
    ) -> dict[str, Any]:
        if _check_role(board_read_role(role)) != "orchestrator":
            raise LedgerError("forbidden", "only the orchestrator may list decisions")
        window = HistoryWindow.parse(
            "decision", limit, after, enabled=self._catalog.decision_log_enabled
        )
        batch = await self._store.list_decisions(governs, window)
        return window.page("decision", [row.render() for row in batch.rows], batch.through)

    async def pending_ask_issues(self, repository: str) -> set[int]:
        if self._human_login is None or repository != self.github_repository:
            return set()
        return await self._store.pending_ask_issues(repository)

    async def goals_use_blockers(self) -> bool:
        return await self._store.goals_use_blockers()

    async def goal(self, role: str, name: str | None) -> dict[str, Any]:
        if _check_role(board_read_role(role)) != "orchestrator":
            raise LedgerError("forbidden", "only the orchestrator may read operator goals")
        if name is not None:
            validate_goal_name(name)
        goals, facts = await self._store.read_goals(
            name,
            self.github_repository,
            self._human_login,
        )
        if not goals:
            if name is not None:
                raise LedgerError("not_found", "goal not found")
            return {"done": False, "goals": []}
        if facts is None or self.github_error is not None:
            raise LedgerError(
                "unavailable", "goal evaluation needs an available GitHub issue projection"
            )
        return report_goals(goals, facts)

    async def list_asks(self, role: str, stale_only: bool) -> list[dict[str, Any]]:
        page = await self.ask_page(role, stale_only)
        if "next_after" in page:
            raise LedgerError("invalid", "use ask_page to read a multi-page history")
        return page["asks"]

    async def ask_page(
        self, role: str, stale_only: bool, *, limit: int | None = None, after: str | None = None
    ) -> dict[str, Any]:
        if board_read_role(role) != "orchestrator":
            raise LedgerError("forbidden", "only the orchestrator may list asks")
        window = HistoryWindow.parse(
            "ask", limit, after, enabled=self._catalog.decision_log_enabled
        )
        batch = await self._store.list_asks(stale_only, window)
        return window.page("ask", [row.render() for row in batch.rows], batch.through)

    async def pull_request(self, repository: str, number: int) -> PullRequest | None:
        return await self._store.pull_request(repository, number)

    async def github_resource(
        self, repository: str, resource: str, scope: str = ""
    ) -> GitHubResource | None:
        return await self._store.github_resource(repository, resource, scope)

    async def github_pull_targets(self, repository: str) -> tuple[PullRequest, ...]:
        return await self._store.github_pull_targets(repository)

    async def github_held_pull_targets(self, repository: str) -> tuple[PullRequest, ...]:
        return await self._store.github_held_pull_targets(repository)

    async def github_unread_junit_heads(
        self, repository: str, targeted: Collection[str]
    ) -> tuple[str, ...]:
        return await self._store.github_unread_junit_heads(repository, targeted)

    async def github_pending_merge_shas(
        self, repository: str, as_of: str, limit: int
    ) -> tuple[PullRequest, ...]:
        return await self._store.github_pending_merge_shas(repository, as_of, limit)

    async def fetch_cursor(self, repository: str, resource: str) -> FetchCursor | None:
        return await self._store.fetch_cursor(repository, resource)

    async def fetch_retry(self, repository: str, resource: str) -> FetchRetry | None:
        return await self._store.fetch_retry(repository, resource)
