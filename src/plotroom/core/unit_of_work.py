"""The unit of work (AD-14): the handle given to one input's work inside the writer transaction.

Everything done through it commits or rolls back together. It is the extension point for later
consequences (adapter cursors, next items, triggers, actions).
"""

from __future__ import annotations

import copy
import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from plotroom.core.actions import Action
from plotroom.core.asks import reconcile_asks
from plotroom.core.budgets import BUDGET_ITEM, BUDGET_THRESHOLD, Budget
from plotroom.core.claim_activity import BranchObservation
from plotroom.core.claim_release import ClaimPolicy, reconcile_proposals
from plotroom.core.claims import Claim, reconcile_claim_pairs
from plotroom.core.conflicts import reconcile
from plotroom.core.decision_log import DecisionLogRef, reference_conditions
from plotroom.core.events import (
    AppendResult,
    Event,
    EventRegistry,
    LedgerError,
    NewEvent,
    format_time,
    validate_fields,
)
from plotroom.core.github import PULL_REQUESTS, FetchCursor, FetchRetry, PullRequest
from plotroom.core.github_projection import (
    ASK_COMMENT_HISTORY,
    CHECKS,
    COMMENTS,
    COMMIT_STATUSES,
    ISSUES,
    KODUS_REVIEW,
    LABELS,
    MAIN,
    MAIN_CI,
    PULL_TEXT,
    THREADS,
    GitHubResource,
)
from plotroom.core.lanes import Lane
from plotroom.core.merge_overlap import PULL_COMPARISON
from plotroom.core.next_items import Item, ItemKind
from plotroom.core.pull_overlaps import reconcile_pull_overlaps
from plotroom.core.remote_jobs import JobTarget, RemoteJobs
from plotroom.core.roles import role_family
from plotroom.core.search_sources import (
    ask_record,
    comment_record,
    decision_record,
    pull_body_record,
    pull_text_record,
    reference_record,
)
from plotroom.core.trigger_actions import SEND
from plotroom.ports.clock import Clock
from plotroom.ports.search import (
    BackfillPage,
    BackfillPosition,
    BackfillSource,
    EmbeddingIndex,
    IndexedEmbedding,
    Search,
    SearchBackfill,
    SearchRecord,
)
from plotroom.ports.store import (
    ClaimWriter,
    ConflictWriter,
    EvidenceWriter,
    PickupStore,
    PickupWriter,
    RemoteJobWriter,
    TrainWriter,
    Transaction,
)
from plotroom.ports.work_items import WorkItem

if TYPE_CHECKING:
    from plotroom.core.ask_checks import Ask, IssueComment
    from plotroom.core.checklists import Checklist, FollowUpStep, ReminderStep
    from plotroom.core.evidence import EvidenceStore, Requirements
    from plotroom.core.goal_projection import StoredGoal
    from plotroom.core.human_queue import Decision
    from plotroom.core.log_retention import KeptLog
    from plotroom.core.outbox import OutboxLease, OutboxMessage
    from plotroom.core.pickup import PickupSettings
    from plotroom.core.train_holds import HoldRouting
    from plotroom.core.trains import TrainStore
    from plotroom.core.triggers import Trigger


def new_event_id() -> str:
    return f"evt_{uuid.uuid7()}"


def _pull_pins(pull: PullRequest) -> tuple[object, ...]:
    return (
        pull.state,
        pull.complete,
        pull.head_sha,
        pull.merge_commit_sha,
        pull.branch,
        pull.head_repository,
    )


def _tip_pins(main: GitHubResource) -> tuple[object, ...]:
    return main.complete, main.attributes.get("branch"), main.attributes.get("head_sha")


def _lane_routing(lane: Lane) -> tuple[object, ...]:
    return lane.worker, lane.branch, lane.branch_pattern, lane.pr, lane.state == "archived"


class EventExpired(Exception):
    """Evidence expired before its result could be recorded."""


class UnitOfWork:
    """One input's transaction, its role and the services its work may use.

    ``role`` is who the input comes from. ``append`` checks events against ``append_role``, which
    is the same role for a plain event input and ``system`` inside a command (core's own handling).
    """

    def __init__(
        self,
        tx: Transaction,
        events: EventRegistry,
        clock: Clock,
        *,
        role: str,
        items: Mapping[str, ItemKind] | None = None,
        append_role: str | None = None,
        id_factory: Callable[[], str] = new_event_id,
        search: Search | None = None,
        conflict_repository: str | None = None,
        train_repository: str | None = None,
        hold_routing: HoldRouting | None = None,
        job_settings: tuple[str, frozenset[JobTarget]] | None = None,
        pickup: PickupSettings | None = None,
        claim_policy: ClaimPolicy | None = None,
        activity_repository: str | None = None,
    ) -> None:
        self._tx = tx
        self._job_project = job_settings[0] if job_settings else None
        self.jobs: RemoteJobs | None = None
        if job_settings and job_settings[1]:
            if not isinstance(tx, RemoteJobWriter):
                raise TypeError("configured store cannot track remote jobs")
            self.jobs = RemoteJobs(self, tx.remote_jobs, *job_settings)
        self.pickup = pickup
        self.evidence_definition: Requirements | None = None
        self.changed_routes: set[str] = set()
        self.changed_owners: set[str] = set()
        self.changed_assignments: set[str] = set()
        self.assignment_lanes: set[str] = set()
        self.claim_policy = claim_policy
        self.activity_repository = activity_repository
        self.claim_reads: dict[str, BranchObservation] | None = None
        self.activity_changed = False
        self._claim_pull_branches: set[str] = set()
        self.conflict_repository = conflict_repository
        self._conflicts_changed = False
        self.train_repository = train_repository
        self.hold_routing = hold_routing
        self.trains_changed = False
        self._read_pulls: dict[int, PullRequest | None] = {}
        self._events = events
        self._clock = clock
        self._role = role
        self._items: Mapping[str, ItemKind] = items if items is not None else {}
        self._append_role = append_role if append_role is not None else role
        self._id_factory = id_factory
        self._search = search
        self._claims_changed = False
        self._pulls_changed = False
        self.all_merge_pulls = False
        self.merge_pull_numbers: set[int] = set()
        self.merge_check_heads: set[str] = set()
        self.merge_observations: dict[int, tuple[PullRequest, bool]] = {}
        # The PR whose merge a fresh read confirmed for this command, before the poll saw it.
        self.merge_confirmed_live: int | None = None
        self._ask_repositories: set[str] = set()
        self._new_reference_asks: list[DecisionLogRef] = []
        self._tick = False
        self._quiet_items = False
        self._quiet_last: dict[str, Item] = {}

    @property
    def evidence(self) -> EvidenceStore:
        if not isinstance(self._tx, EvidenceWriter):
            raise TypeError("configured store cannot record evidence")
        return self._tx.evidence

    @property
    def supports_pickup(self) -> bool:
        return isinstance(self._tx, PickupWriter)

    @property
    def pickups(self) -> PickupStore:
        if not isinstance(self._tx, PickupWriter):
            raise TypeError("configured store cannot record pickups")
        return self._tx.pickups

    @property
    def supports_trains(self) -> bool:
        return isinstance(self._tx, TrainWriter)

    @property
    def trains(self) -> TrainStore:
        if not isinstance(self._tx, TrainWriter):
            raise TypeError("configured store cannot record trains")
        return self._tx.trains

    @property
    def activity(self) -> ClaimWriter:
        if not isinstance(self._tx, ClaimWriter):
            raise TypeError("configured store cannot record claim activity")
        return self._tx

    async def protect_local_work(self, lane: str, paths: Collection[str] | None) -> None:
        # A configuration change cannot stand in for a worker clearing its report.
        if isinstance(self._tx, ClaimWriter):
            (await self.activity.claim_evidence()).guard_release(lane, paths)

    async def saved_vetoes(self) -> set[tuple[str, str]]:
        if not isinstance(self._tx, ClaimWriter):
            return set()
        state = await self.activity.claim_evidence()
        return {
            (lane, key)
            for lane, items in state.items.items()
            for key, item in items.items()
            if item.unpushed
        }

    async def refresh_claims(self, workers: frozenset[str]) -> set[str] | None:
        """Return mapped branch names for the wake filter to publish after commit."""
        if self.claim_policy and (
            self._tick or self.activity_changed or self._claims_changed or self._claim_pull_branches
        ):
            state = await self.activity.claim_evidence(self.claim_policy.repository)
            # A PR might both open and close between two branch reads. Even when
            # it has already closed, require a new complete branch observation.
            for branch in self._claim_pull_branches.intersection(state.branches):
                prior = state.branches[branch]
                if prior.quiet_since is not None:
                    change = BranchObservation(self.claim_policy.repository, branch, self.now())
                    state.branches[branch] = prior.observe(
                        change, fresh_for=self.claim_policy.fresh_for
                    )
                    await self.activity.save_branch_activity(state.branches[branch])
            await reconcile_proposals(self, self.claim_policy, state, tick=self._tick)
            if self.activity_changed or self._claims_changed:
                from plotroom.core.work_items import refresh_idle_workers

                await refresh_idle_workers(self, workers)
            return {
                link.branch
                for paths in state.links.values()
                for links in paths.values()
                for link in links
            }
        return None

    @property
    def conflicts(self) -> ConflictWriter:
        if not isinstance(self._tx, ConflictWriter):
            raise TypeError("configured store cannot record conflict advice")
        return self._tx

    async def bind_ignored_train_result(
        self,
        repository: str,
        candidate: str,
        result_id: str,
        outcome: dict[str, Any],
        *,
        ignored: bool,
    ) -> None:
        """A late report has no effect but its identity cannot attest another candidate."""
        key = f"{repository}:{result_id}"
        receipt = {"candidate": candidate, "outcome": outcome}
        previous = await self._tx.find_noop_receipt("train_result", key)
        if previous is not None and previous != receipt:
            raise LedgerError("conflict", "result identity already used with different inputs")
        if ignored and previous is None:
            await self._tx.insert_noop_receipt("train_result", key, receipt)

    async def publish_train_candidates(self, repository: str) -> None:
        from plotroom.core.conflicts import Inputs
        from plotroom.core.trains import conflict_candidates

        view = await Inputs.read(self.conflicts, repository)
        candidates = conflict_candidates(
            await self.trains.active(repository), view.branch, view.tip, view.pulls
        )
        if candidates != view.candidates:
            await self.conflicts.set_candidates(repository, candidates)
            self.invalidate_conflicts()

    def invalidate_conflicts(self) -> None:
        self._conflicts_changed = True

    async def refresh_conflicts(self) -> None:
        if self.conflict_repository and self._conflicts_changed:
            await reconcile(self, self.conflict_repository)
            self._conflicts_changed = False

    @property
    def role(self) -> str:
        return self._role

    def now(self) -> datetime:
        return self._clock.now()

    async def find_event(self, source: str, kind: str, upstream_id: str) -> Event | None:
        return await self._tx.find_event(source, kind, upstream_id)

    async def latest_event(
        self,
        kind: str,
        *,
        fields: Mapping[str, str | int | bool] | None = None,
        after: int = 0,
    ) -> Event | None:
        return await self._tx.latest_event(kind, fields=fields, after=after)

    async def latest_lane_event(
        self, lane: str, kind: str, *, before: int | None = None
    ) -> Event | None:
        return await self._tx.latest_lane_event(lane, kind, before=before)

    async def latest_run_report(self, run_id: str) -> Event | None:
        return await self._tx.latest_run_report(run_id)

    async def lane_activity(self, lane: str) -> Event | None:
        return await self._tx.lane_activity(lane)

    async def find_claude_turn(self, session: str, aliases: tuple[str, ...]) -> Event | None:
        return await self._tx.find_claude_turn(session, aliases)

    async def bind_claude_turn(self, session: str, aliases: tuple[str, ...], event: str) -> None:
        await self._tx.bind_claude_turn(session, aliases, event)

    async def allocate_seq(self) -> int:
        """The project's next ``seq``; rolled back with the transaction."""
        return await self._tx.allocate_seq()

    async def save_embedding_batch(
        self,
        index: EmbeddingIndex,
        expected: int,
        through: int,
        records: tuple[IndexedEmbedding, ...],
    ) -> bool:
        if self._role != "system":
            raise LedgerError("forbidden", "only core may update the embedding index")
        return await index.commit(self._tx, expected, through, records)

    async def save_search_backfill(
        self,
        index: SearchBackfill,
        source: BackfillSource,
        expected: BackfillPosition,
        page: BackfillPage,
    ) -> bool:
        if self._role != "system":
            raise LedgerError("forbidden", "only core may update search backfill")
        return await index.commit_backfill(self._tx, source, expected, page)

    async def ready_work_items(self) -> tuple[WorkItem, ...]:
        return await self._tx.ready_work_items()

    async def replace_work_items(self, items: tuple[WorkItem, ...]) -> None:
        await self._tx.replace_work_items(items)

    async def claimed_work_items(self) -> set[str]:
        return await self._tx.claimed_work_items()

    async def work_item_holders(self) -> dict[str, list[str]]:
        return await self._tx.work_item_holders()

    async def find_lane(self, lane_id: str) -> Lane | None:
        return await self._tx.find_lane(lane_id)

    async def find_budget(self, run: str) -> Budget | None:
        return await self._tx.find_budget(run)

    async def insert_budget(self, budget: Budget) -> None:
        await self._tx.insert_budget(budget)

    async def reserve_openrouter_key(self, reservation: str, run: str) -> bool:
        return await self._tx.reserve_openrouter_key(reservation, run)

    async def update_budget_spend(self, budget: Budget) -> None:
        await self._tx.update_budget_spend(budget)

    async def has_routes(self) -> bool:
        return await self._tx.has_routes()

    async def find_route(self, action_kind: str) -> str | None:
        return await self._tx.find_route(action_kind)

    async def save_route(self, action_kind: str, lane: str) -> None:
        await self._tx.save_route(action_kind, lane)
        self.changed_routes.add(action_kind)

    async def worker_lanes(self, worker: str) -> list[Lane]:
        return await self._tx.worker_lanes(worker)

    async def branch_lane(self, branch: str) -> Lane | None:
        return await self._tx.branch_lane(branch)

    async def branch_lanes(self, branch: str) -> list[Lane]:
        return await self._tx.branch_lanes(branch)

    async def active_lanes(self) -> list[Lane]:
        return await self._tx.active_lanes()

    async def pull_request(self, repository: str, number: int) -> PullRequest | None:
        pull = await self._tx.pull_request(repository, number)
        # The projector reads before saving. Reuse that row for pin checks in this transaction.
        if self.conflict_repository == repository:
            self._read_pulls[number] = pull
        return pull

    async def open_branch_pull(self, repository: str, branch: str) -> PullRequest | None:
        return await self._tx.open_branch_pull(repository, branch)

    async def deploy_freeze(self) -> str | None:
        return await self._tx.deploy_freeze()

    async def set_deploy_freeze(self, reason: str | None) -> None:
        await self._tx.set_deploy_freeze(reason)
        self.all_merge_pulls = True

    async def open_pulls(self, repository: str) -> tuple[PullRequest, ...]:
        return await self._tx.open_pulls(repository)

    async def detail_capacity_exceeded(self, repository: str) -> bool:
        return await self._tx.detail_capacity_exceeded(repository)

    async def lane_claims(self, lane: str | None = None) -> list[Claim]:
        return await self._tx.lane_claims(lane)

    async def save_claims(self, claims: list[Claim]) -> None:
        self.assignment_lanes.update(claim.lane for claim in claims)
        await self._tx.save_claims(claims)
        self._claims_changed = True

    async def delete_claims(self, lane: str, globs: list[str] | None = None) -> None:
        self.assignment_lanes.add(lane)
        await self._tx.delete_claims(lane, globs)
        self._claims_changed = True

    def pull_overlaps_changed(self) -> None:
        self._pulls_changed = True

    async def refresh_overlaps(
        self, repository: str | None, tree_path: str | None, *, defer_pulls: bool = False
    ) -> None:
        """Reconcile claim pairs and, unless ``defer_pulls``, claims against open pull requests.

        ``defer_pulls`` holds back only the pull request pass; a first pull request walk is still
        projecting those pull requests and its last page runs the pass.
        """
        if not self._claims_changed and not (self._pulls_changed and repository is not None):
            return
        claims = await self.lane_claims()
        if self._claims_changed:
            await reconcile_claim_pairs(self, claims)
        if repository is not None and not defer_pulls:
            await reconcile_pull_overlaps(self, repository, tree_path, claims)

    async def latest_merge_verdict(self, repository: str, number: int) -> Event | None:
        return await self._tx.latest_merge_verdict(repository, number)

    async def save_merge_verdict(self, repository: str, number: int, seq: int) -> None:
        await self._tx.save_merge_verdict(repository, number, seq)

    async def save_pull_request(
        self, pull: PullRequest, *, historical: bool = False, merge_sha_only: bool = False
    ) -> None:
        observe = pull.complete and pull.state == "merged" and not historical
        compare = (
            not historical
            and self.conflict_repository == pull.repository
            and not self._conflicts_changed
        )
        prior = None
        if pull.repository == self.conflict_repository and pull.number in self._read_pulls:
            prior = self._read_pulls.pop(pull.number)
        elif observe or compare or self.claim_policy or self.train_repository == pull.repository:
            prior = await self._tx.pull_request(pull.repository, pull.number)
        if self.claim_policy and (prior is None or _pull_pins(prior) != _pull_pins(pull)):
            for version in (prior, pull):
                if (
                    version
                    and version.state == "open"
                    and (
                        not version.head_repository
                        or version.head_repository.casefold()
                        == self.claim_policy.repository.casefold()
                    )
                ):
                    self._claim_pull_branches.add(version.branch)
        if compare and (prior is None or _pull_pins(prior) != _pull_pins(pull)):
            self._conflicts_changed = True
        if self.train_repository == pull.repository and (
            prior is None or _pull_pins(prior) != _pull_pins(pull)
        ):
            self.trains_changed = True
        if observe:
            transition = prior is None or prior.state != "merged"
            if transition or (
                prior is not None and prior.merge_commit_sha != pull.merge_commit_sha
            ):
                self.merge_observations[pull.number] = (pull, transition)
        await self._tx.save_pull_request(pull)
        if not merge_sha_only:
            self.merge_pull_numbers.add(pull.number)
            self.all_merge_pulls = True  # branch membership may change the first PR on a lane

    async def github_resource(
        self, repository: str, resource: str, scope: str = ""
    ) -> GitHubResource | None:
        return await self._tx.github_resource(repository, resource, scope)

    async def pulls_at_heads(
        self, repository: str, heads: Collection[str]
    ) -> tuple[PullRequest, ...]:
        return await self._tx.pulls_at_heads(repository, heads)

    async def last_job_log(self, repository: str) -> str:
        return await self._tx.last_job_log(repository)

    async def kept_job_logs(
        self, repository: str, after: str, until: str, limit: int
    ) -> tuple[KeptLog, ...]:
        return await self._tx.kept_job_logs(repository, after, until, limit)

    async def mark_job_log(self, repository: str, scope: str, unreachable_since: str) -> None:
        await self._tx.mark_job_log(repository, scope, unreachable_since)

    async def delete_job_log(self, repository: str, scope: str) -> None:
        await self._tx.delete_job_log(repository, scope)

    async def save_github_resource(
        self, repository: str, resource: str, scope: str, result: GitHubResource
    ) -> None:
        if (
            resource == MAIN
            and (self.conflict_repository == repository or self.train_repository == repository)
            and (not self._conflicts_changed or not self.trains_changed)
        ):
            old = await self._tx.github_resource(repository, resource, scope)
            if old is None or _tip_pins(old) != _tip_pins(result):
                self._conflicts_changed = self.trains_changed = True
        await self._tx.save_github_resource(repository, resource, scope, result)
        if self._search is not None and result.complete:
            if resource == COMMENTS:
                for comment in result.records:
                    if comment.key == scope and comment.kind == "issue_comment":
                        await self.index_search_record(comment_record(repository, comment))
            elif resource == PULL_TEXT:
                pull = await self._tx.pull_request(repository, int(scope))
                if pull is not None and (record := pull_text_record(pull, result)) is not None:
                    # Accepted list observations own the live text, including same-version edits.
                    await self.index_search_record(record, only_if_absent=True)
        if resource in (MAIN, MAIN_CI):
            self.all_merge_pulls = True
        elif resource in (CHECKS, COMMIT_STATUSES):
            self.merge_check_heads.add(scope)
        elif resource in (LABELS, THREADS, PULL_COMPARISON, PULL_TEXT, KODUS_REVIEW):
            self.merge_pull_numbers.add(int(scope))
        if resource in {ISSUES, COMMENTS, ASK_COMMENT_HISTORY}:
            self._ask_repositories.add(repository)

    async def index_search_record(
        self, record: SearchRecord, *, only_if_absent: bool = False
    ) -> None:
        if self._search is not None:
            await self._search.index_record(self._tx, record, only_if_absent=only_if_absent)

    async def index_pull_body(self, repository: str, number: int, body: str) -> None:
        await self.index_search_record(pull_body_record(repository, number, body))

    async def fetch_cursor(self, repository: str, resource: str) -> FetchCursor | None:
        return await self._tx.fetch_cursor(repository, resource)

    async def save_fetch_cursor(self, repository: str, resource: str, cursor: FetchCursor) -> None:
        await self._tx.save_fetch_cursor(repository, resource, cursor)
        if resource == PULL_REQUESTS:
            self.all_merge_pulls = True

    async def insert_reference(self, ref: DecisionLogRef) -> None:
        await self._tx.insert_reference(ref)
        await self.index_search_record(reference_record(ref))
        if ref.kind == "ask":
            self._new_reference_asks.append(ref)

    async def find_reference_ask(self, ask_id: str) -> DecisionLogRef | None:
        return await self._tx.find_reference_ask(ask_id)

    async def settle_reference_ask(self, ask_id: str, decision_id: str) -> None:
        await self._tx.settle_reference_ask(ask_id, decision_id)

    async def ask_for_comment(self, repository: str, comment_id: int) -> Ask | None:
        return await self._tx.ask_for_comment(repository, comment_id)

    async def find_ask(self, ask_id: str) -> Ask | None:
        return await self._tx.find_ask(ask_id)

    async def goals_use_blockers(self) -> bool:
        return await self._tx.goals_use_blockers()

    async def save_goal(self, goal: StoredGoal) -> None:
        await self._tx.save_goal(goal)

    async def save_ask(self, ask: Ask) -> None:
        await self._tx.save_ask(ask)
        await self.index_search_record(ask_record(ask))
        self._ask_repositories.add(ask.repository)

    async def unsettled_asks(self, repository: str, *, bounded: bool = True) -> list[Ask]:
        return await self._tx.unsettled_asks(repository, bounded=bounded)

    async def ask_comments(
        self, repository: str, issues: set[int]
    ) -> dict[int, list[IssueComment]]:
        return await self._tx.ask_comments(repository, issues)

    async def ask_comment_histories(
        self, repository: str, issues: set[int]
    ) -> dict[int, tuple[str, frozenset[int]]]:
        return await self._tx.ask_comment_histories(repository, issues)

    async def refresh_asks(
        self, repository: str | None, human_login: str | None, stale_days: int, *, references: bool
    ) -> None:
        if repository is not None and (self._tick or repository in self._ask_repositories):
            await reconcile_asks(self, repository, human_login, stale_days, bounded=references)
        if not references:
            return
        refs = await self._tx.pending_reference_asks() if self._tick else self._new_reference_asks
        for ref in refs:
            conditions = reference_conditions(ref, now=self.now(), stale_days=stale_days)
            for kind, applies in conditions.items():
                if applies is True:
                    await self.raise_item(kind, ref.id, "orchestrator", {"ask_id": ref.id})
                elif applies is False:
                    await self.clear_item(kind, ref.id)

    async def save_fetch_retry(
        self, repository: str, resource: str, retry: FetchRetry | None
    ) -> None:
        await self._tx.save_fetch_retry(repository, resource, retry)

    async def save_lane(self, lane: Lane) -> None:
        from plotroom.core.evidence import REQUEST

        # Removing targets disables the service but cannot retire a worker's dispatch.
        if (
            lane.state == "archived"
            and self._job_project is not None
            and isinstance(self._tx, RemoteJobWriter)
            and await self._tx.remote_jobs.outstanding(self._job_project, lane.id)
        ):
            raise LedgerError("conflict", "reconcile outstanding remote jobs before archiving")
        check_conflicts = self.conflict_repository and not self._conflicts_changed
        if check_conflicts or REQUEST.name in self._items:
            old = await self._tx.find_lane(lane.id)
            if check_conflicts:
                self._conflicts_changed = old is None or _lane_routing(old) != _lane_routing(lane)
            if REQUEST.name in self._items:
                if old is None or (old.state == "archived") != (lane.state == "archived"):
                    self.changed_owners.add(lane.id)
                before = set(old.work_items) if old and old.state != "archived" else set[str]()
                after = set(lane.work_items) if lane.state != "archived" else set[str]()
                self.changed_assignments.update(before ^ after)
        self.activity_changed = True
        await self._tx.save_lane(lane)
        if lane.state == "archived" or (self.pickup and not lane.work_items):
            from plotroom.core.pickup_stops import WORKER_STOPPED

            if self.pickup:
                await self.pickups.remove_monitor(lane.id)
                if lane.state == "archived" and lane.worker not in self.pickup.shared_workers:
                    remaining = await self.worker_lanes(lane.worker)
                    if len(remaining) == 1:
                        await self.pickups.resume(
                            remaining[0].id, self.now(), self.pickup.policy.retries
                        )
            if WORKER_STOPPED.name in self._items:
                stop = await self.active_item(WORKER_STOPPED.name, lane.id)
                if stop and (lane.state == "archived" or stop.context["reason"] == "heartbeat_gap"):
                    await self.clear_item(WORKER_STOPPED.name, lane.id)
        self.all_merge_pulls = True

    async def _settlements(self, lane: str) -> dict[int | str, dict[str, str]]:
        """Only the archive receipt can establish settlement. Completion refs are free text."""
        current = await self.find_lane(lane)
        if current is None or current.state != "archived":
            return {}
        receipt = await self.latest_lane_event(lane, "core.lane_archive_settle")
        if receipt is None:
            return {}
        return {
            row.get("step_id") or row["follow_up_id"]: {
                key: row[key] for key in ("role", "reason", "evidence") if key in row
            }
            for row in receipt.fields["result"]["settled"]
        }

    async def find_checklist(self, lane: str) -> Checklist | None:
        checklist = await self._tx.find_checklist(lane)
        if (
            checklist is None
            or checklist.state != "active"
            or not (settled := await self._settlements(lane))
        ):
            return checklist
        steps = tuple(
            replace(step, settlement=settled.get(index))
            for index, step in enumerate(checklist.steps, 1)
        )
        return replace(checklist, steps=steps)

    async def save_checklist(self, checklist: Checklist) -> None:
        self.activity_changed = True
        self.assignment_lanes.add(checklist.lane)
        await self._tx.save_checklist(checklist)

    async def set_checklist_step_completion(
        self, lane: str, version: int, step: str, completion_ref: str
    ) -> bool:
        changed = await self._tx.set_checklist_step_completion(lane, version, step, completion_ref)
        if changed:
            self.assignment_lanes.add(lane)
        self.activity_changed |= changed
        return changed

    async def follow_up_steps(self, lane: str) -> tuple[FollowUpStep, ...]:
        steps = await self._tx.follow_up_steps(lane)
        if not steps or not (settled := await self._settlements(lane)):
            return steps
        return tuple(replace(step, settlement=settled.get(step.id)) for step in steps)

    async def find_follow_up_step(self, lane: str, step_id: str) -> FollowUpStep | None:
        step = await self._tx.find_follow_up_step(lane, step_id)
        if step is None:
            return None
        return replace(step, settlement=(await self._settlements(lane)).get(step_id))

    async def insert_follow_up_step(self, step: FollowUpStep) -> None:
        await self._tx.insert_follow_up_step(step)

    async def set_follow_up_completion(self, lane: str, step_id: str, completion_ref: str) -> None:
        await self._tx.set_follow_up_completion(lane, step_id, completion_ref)

    async def reminder_steps(self, cutoff: str) -> tuple[ReminderStep, ...]:
        return await self._tx.reminder_steps(cutoff)

    async def enqueue_action(
        self,
        cause: Event,
        kind: str,
        payload: dict[str, Any],
        *,
        discriminator: str = "",
        stable_key: str | None = None,
    ) -> str:
        """Queue an effect in its causing transaction. Reusing a key preserves the first effect."""
        if not kind or ":" in kind:
            raise LedgerError("invalid", "action kind must be nonempty and contain no colon")
        if stable_key is not None:
            budget_stop = (
                kind == SEND
                and cause.source == "core"
                and cause.kind == BUDGET_THRESHOLD
                and cause.fields.get("percent") == 100
                and stable_key == f"{BUDGET_ITEM.name}:{cause.upstream_id}"
                and cause.upstream_id == f"{cause.fields.get('budget_id')}:100"
                and payload.get("lane") == cause.fields.get("lane")
                and payload.get("text") == "stop"
            )
            if self._append_role != "system" or not (
                stable_key.startswith(f"{kind}:") or budget_stop
            ):
                raise LedgerError("forbidden", "only core may supply a stable action key")
        key = stable_key or f"{cause.id}:{kind}:{discriminator}"
        await self._tx.insert_action(Action(key, kind, cause.id, payload))
        return key

    async def bridge_action(
        self, workers: tuple[str, ...], now: str, act_id: str | None = None
    ) -> Action | None:
        return await self._tx.bridge_action(workers, now, act_id)

    async def update_action(self, action: Action) -> None:
        if self._append_role != "system":
            raise LedgerError("forbidden", "only core may update a committed action")
        await self._tx.update_action(action)

    async def insert_outbox(self, message: OutboxMessage) -> None:
        await self._tx.insert_outbox(message)

    async def insert_decision(self, decision: Decision) -> None:
        await self._tx.insert_decision(decision)
        await self.index_search_record(decision_record(decision))

    async def lease_outbox(self, lease_id: str, now: str, expires_at: str) -> OutboxLease | None:
        return await self._tx.lease_outbox(lease_id, now, expires_at)

    async def complete_outbox(self, lease_id: str, now: str) -> str | None:
        return await self._tx.complete_outbox(lease_id, now)

    async def retire_stale_outbox(self) -> None:
        await self._tx.retire_stale_outbox(format_time(self.now()))

    async def find_trigger(self, trigger_id: str) -> Trigger | None:
        return await self._tx.find_trigger(trigger_id)

    async def open_triggers(self) -> list[Trigger]:
        return await self._tx.open_triggers()

    async def save_trigger(self, trigger: Trigger) -> None:
        await self._tx.save_trigger(trigger)

    async def first_matching_pull(self, repository: str, pattern: str) -> int | None:
        return await self._tx.first_matching_pull(repository, pattern)

    def item_kind(self, kind: str) -> ItemKind:
        if kind not in self._items:
            raise LedgerError("invalid", f"unknown next item kind {kind!r}")
        return self._items[kind]

    async def find_item(self, item_id: str) -> Item | None:
        return await self._tx.find_item(item_id)

    def quiet_items(self) -> None:
        """Save this input's items without a change row each; one row per role covers the batch.

        Call before the first item is saved. ``flush_item_changes`` records the change.
        """
        self._quiet_items = True

    async def save_item(self, item: Item, *, record_change: bool = True) -> None:
        await self._tx.save_item(item, record_change=record_change and not self._quiet_items)
        if not record_change or not self._quiet_items:
            return
        last = self._quiet_last.get(item.role)
        if last is None or item.seq > last.seq:
            self._quiet_last[item.role] = item

    async def flush_item_changes(self) -> None:
        """Record a quiet batch's change rows: the highest-seq item of each role in it.

        A role-filtered waiter reads only its own role's rows, so each role needs one.
        """
        pending = sorted(self._quiet_last.values(), key=lambda item: item.seq)
        self._quiet_last = {}
        for item in pending:
            await self._tx.record_item_change(item)

    async def raise_item(
        self,
        kind: str,
        subject_ref: str,
        role: str,
        context: dict[str, Any],
        *,
        current_at: Callable[[datetime], bool] | None = None,
        state: Literal["open", "snoozed"] = "open",
    ) -> Item:
        """Publish or update an occurrence while its evidence is current."""
        registered = self.item_kind(kind)
        role_family(role)
        key = f"{kind}:{subject_ref}"
        current = await self._tx.active_item(key)
        if current is not None and (not registered.state_backed or current.context == context):
            item = current
        elif current is not None:
            item = replace(current, state=state, context=context, seq=await self.allocate_seq())
        else:
            seq = await self.allocate_seq()
            item = Item(
                f"item_{seq}",
                kind,
                subject_ref,
                key,
                role,
                registered.rank_class,
                state,
                seq,
                None,
                seq,
                context,
                registered.suggested_actions,
            )
        if current_at is not None and not current_at(self.now()):
            raise EventExpired
        if item is not current:
            await self.save_item(item)
        return item

    async def active_item(self, kind: str, subject_ref: str) -> Item | None:
        return await self._tx.active_item(f"{kind}:{subject_ref}")

    async def active_item_subjects(self, kind: str) -> set[str]:
        return await self._tx.active_item_subjects(kind)

    async def active_items(self, kind: str) -> list[Item]:
        return await self._tx.active_items(kind)

    async def clear_item(self, kind: str, subject_ref: str) -> None:
        await self.clear_state_item(self.item_kind(kind), subject_ref)

    async def clear_state_item(self, kind: ItemKind, subject_ref: str) -> None:
        """Also used during startup to retire items of a now-disabled feature."""
        if not kind.state_backed:
            raise LedgerError("invalid", f"{kind.name!r} is not state-backed")
        if (item := await self._tx.active_item(f"{kind.name}:{subject_ref}")) is not None:
            seq = await self.allocate_seq()
            await self.save_item(replace(item, state="closed", closed_seq=seq, seq=seq))

    async def retire_item(self, kind: str, subject_ref: str) -> None:
        """Close an acknowledgeable item whose reason to be looked at is gone.

        The write an acknowledgement makes, for a condition the daemon can judge itself.
        """
        registered = self.item_kind(kind)
        if registered.state_backed or not registered.acknowledgeable:
            raise LedgerError("invalid", f"{kind!r} cannot be retired")
        if (item := await self._tx.active_item(f"{kind}:{subject_ref}")) is not None:
            seq = await self.allocate_seq()
            await self.save_item(replace(item, state="closed", closed_seq=seq, seq=seq))

    async def append(
        self, event: NewEvent, *, current_at: Callable[[datetime], bool] | None = None
    ) -> AppendResult:
        """Validate, deduplicate, number and store ``event``.

        A duplicate of ``(source, kind, upstream_id)`` returns the stored event with
        ``created=False`` and touches nothing: no ``seq`` is consumed. The identity is checked
        first, the duplicate lookup next, and the declared fields only for a new event.
        A new event whose evidence fails ``current_at`` at its observation time is not inserted.
        """
        registered = self._events.validate_identity(self._append_role, event)
        existing = await self._tx.find_event(event.source, event.kind, event.upstream_id)
        if existing is not None:
            return AppendResult(existing, False)
        # One copy is validated and stored: the caller owns event.fields and may change it while
        # this input awaits the store.
        fields = copy.deepcopy(event.fields)
        validate_fields(registered.fields, fields, event.kind)
        seq = await self._tx.allocate_seq()
        event_id = self._id_factory()
        observed_at = self._clock.now()
        if current_at is not None and not current_at(observed_at):
            raise EventExpired
        stored = Event(
            seq=seq,
            id=event_id,
            source=event.source,
            kind=event.kind,
            upstream_id=event.upstream_id,
            lane_id=event.lane_id,
            fields=fields,
            body=event.body,
            observed_at=format_time(observed_at),
        )
        await self._tx.insert_event(stored)
        if event.kind == "core.tick":
            self._tick = True
        if self._search is not None:
            await self._search.index(self._tx, stored)
        return AppendResult(stored, True)
