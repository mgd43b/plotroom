"""Ordered trains over temporary project ledgers and a synchronous queue double."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, inspect
from sqlalchemy.ext.asyncio import create_async_engine

from fakes import FixedClock, commit_status_evidence
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.adapters.store_sqlite.ledger_sql import SqliteTransaction
from plotroom.adapters.store_sqlite.migrations import train_schema
from plotroom.adapters.store_sqlite.trains_sql import SqliteTrains
from plotroom.core.catalog import build_catalog
from plotroom.core.conflicts import REMERGE, WARNING
from plotroom.core.events import EventKind, LedgerError
from plotroom.core.github import PULL_REQUESTS, FetchCursor
from plotroom.core.github_projection import (
    CHECKS,
    COMMIT_STATUSES,
    LABELS,
    MAIN,
    MAIN_CI,
    PULL_TEXT,
    THREADS,
    GitHubResource,
)
from plotroom.core.lanes import Lane
from plotroom.core.ledger import Ledger
from plotroom.core.merge_controller import (
    MERGE_OBSERVED,
    MERGE_READY,
    MERGE_STAGED,
    reconcile_merge_controller,
)
from plotroom.core.merge_gate import GateSnapshot
from plotroom.core.merge_overlap import PULL_COMPARISON
from plotroom.core.trains import (
    TRAIN_CHANGED,
    TRAIN_FIELDS,
    TRAIN_REVIEW,
    TrainLimits,
    TrainMember,
    TrainPins,
    TrainQueue,
    TrainResult,
    conflict_candidates,
)
from plotroom.core.trigger_actions import SEND, DeliveryRoute
from plotroom.core.unit_of_work import UnitOfWork
from test_conflicts import Mirror, items
from test_github_details import MAIN_SHA, NOW, REPO
from test_merge_gate_main import BRANCH, CHECKED_AT, FIX, POLICY, main, record
from test_merge_gate_rule2 import CHECK, PULL

LIMITS = TrainLimits(max_size=2, max_depth=3)


def sha(n: int) -> str:
    return f"{n:040x}"


def pins(n: int, *numbers: int, parent: TrainPins | None = None) -> TrainPins:
    predecessor = parent.candidate_sha if parent else None
    return TrainPins(
        predecessor or MAIN_SHA, sha(n), tuple(TrainMember(i, sha(i)) for i in numbers), predecessor
    )


FIRST = pins(101, 1, 2)
SECOND = pins(102, 3, parent=FIRST)
THIRD = pins(103, 4, parent=SECOND)
INDEPENDENT = pins(104, 5)
PASS = TrainResult("run-a", True)


class QueueDouble:
    """The two comparisons and the update take place without yielding."""

    def __init__(self, current: TrainPins = FIRST) -> None:
        self.tip = current.base_sha
        self.current = current
        self.writes: list[TrainPins] = []

    def land(self, repository: str, expected: TrainPins) -> bool:
        assert repository == REPO
        if self.tip != expected.base_sha or self.current != expected or expected in self.writes:
            return False
        self.writes.append(expected)
        self.tip = expected.candidate_sha
        return True


def install(connection: Connection) -> None:
    if not inspect(connection).has_table("trains"):
        with Operations.context(MigrationContext.configure(connection)):
            train_schema.upgrade()


@asynccontextmanager
async def project(root: Path, *, routed: bool = True) -> AsyncGenerator[TrainQueue]:
    store = SqliteStore("test", root)
    await store.migrate()
    await store.close()
    catalog = build_catalog(frozenset({"worker1"}), github_repository=REPO)
    catalog.events.register(EventKind(TRAIN_CHANGED, TRAIN_FIELDS, frozenset({"system"})))
    catalog.register_item(TRAIN_REVIEW)
    engine = create_async_engine(f"sqlite+aiosqlite:///{store.path}")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(install)
            tx = SqliteTransaction(connection)
            uow = UnitOfWork(
                tx, catalog.events, FixedClock(CHECKED_AT), role="system", items=catalog.items
            )
            routes = {"worker1": DeliveryRoute("switchboard", "test")} if routed else {}
            yield TrainQueue(uow, SqliteTrains(lambda: connection), REPO, LIMITS, routes)
    finally:
        await engine.dispose()


async def project_pulls(
    queue: TrainQueue,
    *,
    tip: str = MAIN_SHA,
    red: bool = False,
    fix: bool = False,
    pending: int = 0,
) -> None:
    uow = queue.uow
    refs = {"head_sha": tip, "branch": BRANCH}
    await uow.save_fetch_cursor(REPO, PULL_REQUESTS, FetchCursor(NOW, NOW, 1))
    await uow.save_github_resource(REPO, MAIN, "", GitHubResource((), attributes=refs, as_of=NOW))
    ci = main(record(1, "startup_failure" if red else "success", sha=tip))
    await uow.save_github_resource(
        REPO, MAIN_CI, "", replace(ci, attributes={**ci.attributes, **refs})
    )
    for i in range(1, 9):
        head = sha(i)
        pull = replace(PULL, number=i, head_sha=head, branch=f"work/{i}")
        await uow.save_pull_request(pull)
        attrs = {"head_sha": head, "pull_version": pull.version, "pull_updated_at": NOW}
        check = replace(CHECK, fields={**CHECK.fields, "head_sha": head})
        if pending == i:
            check = replace(check, fields={**check.fields, "status": "queued", "conclusion": None})
        await uow.save_github_resource(REPO, CHECKS, head, GitHubResource((check,), as_of=NOW))
        await uow.save_github_resource(
            REPO, COMMIT_STATUSES, head, commit_status_evidence(REPO, head, NOW)
        )
        label = {"login": "editor", "actor_type": "User", "event_id": 1}
        for resource, extra in (
            (
                LABELS,
                {
                    "labels": {FIX: "editor"} if fix else {},
                    "label_provenance": {FIX: label} if fix else {},
                },
            ),
            (PULL_TEXT, {"body": "", "commit_count": 1, "commit_messages": ["Refs"]}),
            (THREADS, {}),
            (
                PULL_COMPARISON,
                {
                    "main_tip": tip,
                    "branch": BRANCH,
                    "merge_base": tip,
                    "pull_paths": ["a"],
                    "main_paths": [],
                },
            ),
        ):
            await uow.save_github_resource(
                REPO, resource, str(i), GitHubResource((), attributes={**attrs, **extra}, as_of=NOW)
            )


async def stack(queue: TrainQueue) -> None:
    await project_pulls(queue)
    for train in (FIRST, SECOND, THIRD, INDEPENDENT):
        await queue.submit("clerk", train)


@pytest.mark.parametrize(("size", "depth"), [(0, 1), (1, 0), (-1, 1), (True, 1)])
def test_positive_limits(size: int, depth: int) -> None:
    with pytest.raises(ValueError, match="positive"):
        TrainLimits(size, depth)


async def test_limits_are_inclusive_and_refusal_leaves_all_pins_intact(tmp_path: Path) -> None:
    async with project(tmp_path) as queue:
        await stack(queue)
        expected = await queue.store.active(REPO)
        assert [t.depth for t in expected] == [1, 2, 3, 1]
        assert all(t.limits == LIMITS for t in expected)
        for bad in (
            pins(105, 6, 7, 8),
            pins(105, 6, parent=THIRD),
            pins(105, 6, 6),
            pins(105, 1),
            pins(105, 99),
            pins(105),
            replace(FIRST, members=FIRST.members[::-1]),
            replace(pins(105, 6), base_sha=sha(999)),
            replace(pins(105, 6, parent=FIRST), predecessor=None),
            replace(pins(105, 6, parent=FIRST), candidate_sha=MAIN_SHA),
        ):
            with pytest.raises(LedgerError):
                await queue.submit("clerk", bad)
        assert await queue.store.active(REPO) == expected
    async with project(tmp_path) as queue:
        assert await queue.store.active(REPO) == expected
        assert await queue.store.get(REPO, sha(105)) is None


async def test_worker_and_result_substitutions_leave_verdict_and_audit_intact(
    tmp_path: Path,
) -> None:
    async with project(tmp_path) as queue:
        await stack(queue)
        with pytest.raises(LedgerError, match="clerk"):
            await queue.record("worker:worker1", FIRST, PASS)
        await queue.record("clerk", FIRST, PASS)
        audit = await queue.uow.latest_event(TRAIN_CHANGED)
        verdict = await queue.gate("orchestrator", FIRST, POLICY)
        assert verdict.verdict == "MERGE"
        reordered = replace(FIRST, members=FIRST.members[::-1])
        for altered, result in (
            (reordered, PASS),
            (SECOND, PASS),
            (FIRST, TrainResult("other", True)),
            (FIRST, replace(PASS, passed=False)),
            (replace(FIRST, base_sha=sha(8)), PASS),
            (replace(FIRST, members=(TrainMember(True, sha(1)), FIRST.members[1])), PASS),
        ):
            with pytest.raises(LedgerError):
                await queue.record("clerk", altered, result)
        double = QueueDouble()
        assert (await queue.gate("clerk", reordered, POLICY, fixture=double)).verdict == "REFUSE"
        assert not double.writes
        assert await queue.uow.latest_event(TRAIN_CHANGED) == audit
        assert await queue.gate("clerk", FIRST, POLICY) == verdict


async def test_scale_readiness_authority_and_projection_races_after_restart(tmp_path: Path) -> None:
    double = QueueDouble()
    async with project(tmp_path) as queue:
        await stack(queue)
        await queue.record("clerk", FIRST, PASS)
        assert (await queue.gate("orchestrator", FIRST, POLICY)).verdict == "MERGE"
    async with project(tmp_path) as queue:
        await queue.record("orchestrator", FIRST, PASS)
        for role in ("worker:worker1", "observer", "system"):
            with pytest.raises(LedgerError, match="clerk"):
                await queue.submit(role, INDEPENDENT)
            with pytest.raises(LedgerError, match="clerk"):
                await queue.gate(role, FIRST, POLICY, fixture=double)
        unavailable = await queue.gate(
            "clerk",
            FIRST,
            POLICY,
            fixture=double,
            availability=lambda snapshot: replace(snapshot, github_unavailable=True),
        )
        assert unavailable.reasons[0].code == "pr_unavailable"

        def ready(snapshot: GateSnapshot) -> bool:
            return snapshot.pull is not None and snapshot.pull.number == 1

        refreshing = replace(POLICY, scale_mode=True, scale_ready=ready)
        refresh = await queue.gate("clerk", FIRST, refreshing, fixture=double)
        assert refresh.reasons[0].code == "pr_unavailable"
        assert refresh.pr == 2
        await project_pulls(queue, tip=sha(999))
        moved = await queue.gate("clerk", FIRST, POLICY, fixture=double)
        assert moved.reasons[0].code == "main_moved"
        await queue.reconcile()
        await project_pulls(queue)
        assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).verdict == "REFUSE"
        assert await queue.store.waiting(REPO) == (1, 2, 3, 4, 5)
        assert not double.writes


async def test_failed_ancestor_replays_once_and_preserves_independent_train(tmp_path: Path) -> None:
    failure = TrainResult("run-a", False, failed_pr=2)
    async with project(tmp_path) as queue:
        await stack(queue)
        await queue.uow.save_lane(Lane("lane2", "worker1", (), "work/2"))
        await queue.record("orchestrator", THIRD, TrainResult("run-b", True))
        await queue.record("clerk", FIRST, failure)
        last = await queue.uow.latest_event(TRAIN_CHANGED)
    async with project(tmp_path) as queue:
        await queue.record("clerk", FIRST, failure)
        await queue.record("clerk", SECOND, TrainResult("late", True))
        assert await queue.uow.latest_event(TRAIN_CHANGED) == last
        assert [t.pins for t in await queue.store.active(REPO)] == [INDEPENDENT]
        assert await queue.store.waiting(REPO) == (1, 3, 4)
        for child in (SECOND, THIRD):
            train = await queue.store.get(REPO, child.candidate_sha)
            assert train
            assert train.state == "discarded"
            assert (await queue.gate("clerk", child, POLICY)).verdict == "REFUSE"
        assert not await queue.uow.active_items(TRAIN_REVIEW.name)
        await queue.submit("clerk", pins(201, 1, 3))
        assert await queue.store.waiting(REPO) == (4,)
    store = SqliteStore("test", tmp_path)
    try:
        [queued] = await store.pending_actions(after=0, limit=10)
        assert queued.action.kind == SEND
        assert queued.action.key == f"{SEND}:train_hold:{REPO}:{FIRST.candidate_sha}:2"
        assert queued.action.payload["worker"] == "worker1"
        assert "#2" in queued.action.payload["text"]
    finally:
        await store.close()


@pytest.mark.parametrize("culprit", [None, 7, 2])
async def test_unknown_or_unroutable_failure_escalates(tmp_path: Path, culprit: int | None) -> None:
    async with project(tmp_path, routed=False) as queue:
        await stack(queue)
        await queue.uow.save_lane(Lane("lane2", "worker1", (), "work/2"))
        await queue.record("clerk", FIRST, TrainResult("failure", False, culprit))
        [item] = await queue.uow.active_items(TRAIN_REVIEW.name)
        assert item.context["candidate_sha"] == FIRST.candidate_sha
        assert await queue.store.waiting(REPO) == ((1, 3, 4) if culprit == 2 else (3, 4))


async def test_double_compares_both_pins_and_observation_promotes_child(tmp_path: Path) -> None:
    double = QueueDouble()
    async with project(tmp_path) as queue:
        await stack(queue)
        assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).verdict == "REFUSE"
        await queue.record("clerk", FIRST, PASS)
        await queue.record("clerk", SECOND, TrainResult("run-b", True))
        assert (await queue.gate("clerk", SECOND, POLICY)).verdict == "REFUSE"
        verdict = await queue.gate("orchestrator", FIRST, POLICY)
        assert verdict.verdict == "MERGE"
        assert verdict.pins == FIRST
        for tip, candidate in (
            (sha(6), FIRST),
            (MAIN_SHA, replace(FIRST, candidate_sha=sha(6))),
            (MAIN_SHA, replace(FIRST, members=FIRST.members[::-1])),
        ):
            double.tip, double.current = tip, candidate
            assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).verdict == "REFUSE"
        assert not double.writes
        double.current = FIRST
        assert await queue.gate("clerk", FIRST, POLICY, fixture=double) == verdict
        assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).verdict == "REFUSE"
        assert double.writes == [FIRST]
        await project_pulls(queue, tip=double.tip)
        await queue.reconcile()
        assert (await queue.gate("clerk", SECOND, POLICY)).verdict == "REFUSE"
        for member in FIRST.members:
            pull = await queue.uow.pull_request(REPO, member.pr)
            assert pull
            await queue.uow.save_pull_request(
                replace(pull, state="merged", merge_commit_sha=double.tip)
            )
        await queue.reconcile()
        await queue.reconcile()
        landed = await queue.store.get(REPO, FIRST.candidate_sha)
        assert landed
        assert landed.state == "landed"
        assert (await queue.gate("clerk", SECOND, POLICY)).verdict == "MERGE"


async def test_dispatch_rechecks_each_member_fixed_rules_freeze_and_main(tmp_path: Path) -> None:
    double = QueueDouble()
    async with project(tmp_path) as queue:
        await stack(queue)
        await queue.record("clerk", FIRST, PASS)
        assert (await queue.gate("clerk", FIRST, POLICY)).verdict == "MERGE"
        await queue.uow.set_deploy_freeze("deploy")
        assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).reasons[
            0
        ].code == "deploy_window"
        await queue.uow.set_deploy_freeze(None)
        await project_pulls(queue, pending=2)
        assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).reasons[
            0
        ].code == "checks_pending"
        await project_pulls(queue, red=True)
        assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).reasons[
            0
        ].code == "main_red"
        await project_pulls(queue, red=True, fix=True)
        assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).reasons[
            0
        ].code == "marked_fix"
        assert (await queue.gate("orchestrator", FIRST, POLICY)).verdict == "MERGE"
        labels = await queue.uow.github_resource(REPO, LABELS, "2")
        assert labels
        await queue.uow.save_github_resource(
            REPO,
            LABELS,
            "2",
            replace(labels, attributes={**labels.attributes, "labels": {}, "label_provenance": {}}),
        )
        mixed = await queue.gate("orchestrator", FIRST, POLICY, fixture=double)
        assert mixed.reasons[0].code == "main_red"
        assert mixed.pr == 2
        await project_pulls(queue)
        pull = await queue.uow.pull_request(REPO, 2)
        assert pull
        await queue.uow.save_pull_request(replace(pull, head_sha=sha(9)))
        assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).verdict == "REFUSE"
        await queue.reconcile()
        await project_pulls(queue)
        assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).verdict == "REFUSE"
        assert await queue.store.tracked(REPO, 2)
        assert not double.writes


@pytest.mark.parametrize("controller", [False, True])
async def test_submission_retires_existing_head_offers_before_controller_refresh(
    tmp_path: Path, controller: bool
) -> None:

    async with project(tmp_path) as queue:
        await project_pulls(queue)
        policy = replace(POLICY, controller_merges=controller)
        await reconcile_merge_controller(
            queue.uow,
            REPO,
            policy,
            github_unavailable=False,
            clerk=True,
            stage_fixture_merges=False,
            branch_updates=False,
        )
        assert await queue.uow.active_item(MERGE_READY, "1")
        await queue.submit("clerk", FIRST)
        for number in (1, 2):
            assert not await queue.uow.active_item(MERGE_READY, str(number))
            assert await queue.store.tracked(REPO, number)
        assert await queue.uow.active_item(MERGE_READY, "3")
        await queue.record("orchestrator", FIRST, PASS)
        assert (await queue.gate("clerk", FIRST, policy)).verdict == "MERGE"
        assert not await queue.uow.latest_event(MERGE_STAGED)


async def test_conflict_feed_tracks_each_active_stack_and_preserves_unrelated_pins(
    tmp_path: Path,
) -> None:

    async with project(tmp_path) as queue:
        await stack(queue)
        pulls = {p.number: p for p in await queue.uow.open_pulls(REPO)}
        active = await queue.store.active(REPO)
        feed = conflict_candidates(active, BRANCH, MAIN_SHA, pulls)
        assert list(feed.values()) == [
            FIRST.candidate(),
            replace(
                SECOND.candidate(),
                tip=MAIN_SHA,
                members=FIRST.candidate().members + SECOND.candidate().members,
            ),
            replace(
                THIRD.candidate(), tip=MAIN_SHA, members=tuple((i, sha(i)) for i in range(1, 5))
            ),
            INDEPENDENT.candidate(),
        ]
        assert max(feed) < -1
        assert not conflict_candidates(active, "other", MAIN_SHA, pulls)
        assert not conflict_candidates(active, BRANCH, sha(999), pulls)
        changed = {**pulls, 2: replace(pulls[2], head_sha=sha(20))}
        unaffected = {
            key: value for key, value in feed.items() if value.sha == INDEPENDENT.candidate_sha
        }
        assert conflict_candidates(active, BRANCH, MAIN_SHA, changed) == unaffected
        await queue.record("clerk", FIRST, TrainResult("failed", False, 2))
        assert (
            conflict_candidates(await queue.store.active(REPO), BRANCH, MAIN_SHA, pulls)
            == unaffected
        )


@asynccontextmanager
async def board(root: Path, mirror: Mirror | None = None) -> AsyncGenerator[Ledger]:
    store = SqliteStore("test", root)
    await store.migrate()
    ledger = Ledger(
        store,
        build_catalog(frozenset({"worker1", "worker2"}), github_repository=REPO),
        FixedClock(CHECKED_AT),
        github_repository=REPO,
        merge_gate_policy=POLICY,
        live_merge_controller=True,
        conflict_checker=mirror,
    )
    ledger.start()
    try:
        await ledger.set_github_error(None)
        await ledger.initialize_overlaps()
        yield ledger
    finally:
        await ledger.stop()
        await store.close()


async def test_queue_only_collision_prompts_each_waiter_once_after_observation(
    tmp_path: Path,
) -> None:
    mirror = Mirror()
    mirror.collisions = {FIRST.candidate_sha}
    double = QueueDouble()
    async with project(tmp_path) as queue:
        await project_pulls(queue)
        for n in (3, 4):
            await queue.uow.save_lane(Lane(f"waiting-{n}", f"worker{n - 2}", (), f"work/{n}"))
        await queue.submit("clerk", FIRST)
        await queue.record("clerk", FIRST, PASS)
        [candidate] = conflict_candidates(
            await queue.store.active(REPO),
            BRANCH,
            MAIN_SHA,
            {p.number: p for p in await queue.uow.open_pulls(REPO)},
        ).values()

    async with board(tmp_path, mirror) as ledger:
        await ledger.set_conflict_candidate(candidate)
        while await ledger.refresh_conflicts():
            pass
        warnings = await items(ledger, WARNING)
        assert {w.context["lane"] for w in warnings} == {"waiting-3", "waiting-4", None}
        assert all(
            row["candidate"] == candidate.sha
            for warning in warnings
            for row in warning.context["comparisons"]
        )

    async with project(tmp_path) as queue:
        verdict = await queue.gate("clerk", FIRST, POLICY)
        assert verdict.verdict == "MERGE"
        assert await queue.gate("clerk", FIRST, POLICY, fixture=double) == verdict

    async def observe(uow: UnitOfWork) -> None:
        for member in FIRST.members:
            pull = await uow.pull_request(REPO, member.pr)
            assert pull
            await uow.save_pull_request(replace(pull, state="merged", merge_commit_sha=double.tip))
        await uow.save_github_resource(
            REPO,
            MAIN,
            "",
            GitHubResource((), attributes={"branch": BRANCH, "head_sha": double.tip}, as_of=NOW),
        )

    mirror.landed.add((double.tip, double.tip))
    async with board(tmp_path, mirror) as ledger:
        await ledger.run("system", observe)
        assert not await items(ledger, WARNING)
        await ledger.refresh_conflicts()
        # The same conflict can now exist against main. No queue warning survives.
        assert all(
            "candidate" not in row
            for warning in await items(ledger, WARNING)
            for row in warning.context["comparisons"]
        )
        prompts = await items(ledger, REMERGE)
        assert sorted((p.context["pr"], p.role) for p in prompts) == [
            (3, "worker:worker1"),
            (4, "worker:worker2"),
        ]
        for prompt in prompts:
            assert prompt.context["merge_sha"] == FIRST.candidate_sha
            await ledger.execute("orchestrator", "ack", prompt.id, {"item": prompt.id})
    async with board(tmp_path, mirror) as ledger:
        await ledger.run("system", observe)
        await ledger.refresh_conflicts()
        assert not await items(ledger, REMERGE)
        assert len([e for e in await ledger.events_after(0) if e.kind == MERGE_OBSERVED]) == 2


async def test_default_small_github_project_keeps_head_command_and_no_train_work(
    tmp_path: Path,
) -> None:
    async with project(tmp_path) as queue:
        await project_pulls(queue)
    async with board(tmp_path) as ledger:
        await ledger.refresh_merge_controller()
        verdict = await ledger.merge_gate("clerk", 1)
        assert verdict.verdict == "MERGE"
        assert verdict.head_sha == sha(1)
        offers = await items(ledger, MERGE_READY)
        [offer] = [item for item in offers if item.context["number"] == 1]
        assert offer.context["command"] == (
            f"gh pr merge 1 --repo {REPO} --merge --match-head-commit {sha(1)}"
        )
        assert offer.context["merge_gate"] == {
            "pr": 1,
            "expected_head_sha": sha(1),
            "expected_main_sha": MAIN_SHA,
        }
        assert not await ledger.pending_actions(after=0, skip_branch_updates=False)
        assert not any(event.kind == TRAIN_CHANGED for event in await ledger.events_after(0))
    async with project(tmp_path) as queue:
        assert not await queue.store.active(REPO)
        assert not await queue.store.waiting(REPO)
        assert not await queue.store.tracked(REPO, 1)
