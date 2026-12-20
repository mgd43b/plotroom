"""Ordered trains over temporary project ledgers and a synchronous queue double."""

import sqlite3
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, closing
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from conftest import write_config
from fakes import FixedClock, commit_status_evidence
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.app.config import ConfigError, load_config
from plotroom.core.catalog import build_catalog
from plotroom.core.conflicts import REMERGE, WARNING
from plotroom.core.events import LedgerError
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
from test_conflicts import Mirror, details, items
from test_epic3_e2e import LocalPlotroom, tools
from test_epic3_e2e import local_plotroom as local_plotroom
from test_github_details import MAIN_SHA, NOW, REPO
from test_github_scale import COLD, Host, rig
from test_merge_controller_e2e import MAIN as ENTERPRISE_TIP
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


@asynccontextmanager
async def project(root: Path, *, routed: bool = True) -> AsyncGenerator[TrainQueue]:
    store = SqliteStore("test", root)
    await store.migrate()
    catalog = build_catalog(frozenset({"worker1"}), github_repository=REPO)
    try:
        async with store.transaction() as tx:
            uow = UnitOfWork(
                tx, catalog.events, FixedClock(CHECKED_AT), role="system", items=catalog.items
            )
            routes = {"worker1": DeliveryRoute("switchboard", "test")} if routed else {}
            yield TrainQueue(uow, uow.trains, REPO, LIMITS, routes)
    finally:
        await store.close()


async def project_pulls(
    uow: UnitOfWork,
    *,
    tip: str = MAIN_SHA,
    red: bool = False,
    fix: bool = False,
    pending: int = 0,
) -> None:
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
    await project_pulls(queue.uow)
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
        await project_pulls(queue.uow, tip=sha(999))
        moved = await queue.gate("clerk", FIRST, POLICY, fixture=double)
        assert moved.reasons[0].code == "main_moved"
        await queue.reconcile()
        await project_pulls(queue.uow)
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
        await project_pulls(queue.uow, tip=double.tip)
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
        await project_pulls(queue.uow, pending=2)
        assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).reasons[
            0
        ].code == "checks_pending"
        await project_pulls(queue.uow, red=True)
        assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).reasons[
            0
        ].code == "main_red"
        await project_pulls(queue.uow, red=True, fix=True)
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
        await project_pulls(queue.uow)
        pull = await queue.uow.pull_request(REPO, 2)
        assert pull
        await queue.uow.save_pull_request(replace(pull, head_sha=sha(9)))
        assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).verdict == "REFUSE"
        await queue.reconcile()
        await project_pulls(queue.uow)
        assert (await queue.gate("clerk", FIRST, POLICY, fixture=double)).verdict == "REFUSE"
        assert await queue.store.tracked(REPO, 2)
        assert not double.writes


@pytest.mark.parametrize("controller", [False, True])
async def test_submission_retires_existing_head_offers_before_controller_refresh(
    tmp_path: Path, controller: bool
) -> None:

    async with project(tmp_path) as queue:
        await project_pulls(queue.uow)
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
async def board(
    root: Path,
    mirror: Mirror | None = None,
    *,
    enabled: bool = True,
    controller: bool = False,
    deferred: bool = False,
) -> AsyncGenerator[Ledger]:
    store = SqliteStore("test", root)
    await store.migrate()
    ledger = Ledger(
        store,
        build_catalog(frozenset({"worker1", "worker2"}), github_repository=REPO),
        FixedClock(CHECKED_AT),
        github_repository=REPO,
        merge_gate_policy=replace(POLICY, controller_merges=controller),
        train_limits=LIMITS if enabled else None,
        live_merge_controller=True,
        conflict_checker=mirror,
    )
    ledger.start()
    ledger.scale_refreshing = deferred
    try:
        await ledger.set_github_error(None)
        await ledger.initialize_overlaps()
        yield ledger
    finally:
        await ledger.stop()
        await store.close()


@pytest.mark.parametrize("move", ["head", "tip", "outside-train"])
@pytest.mark.parametrize("now_conflicts", [False, True])
async def test_restore_mirror_with_unchanged_candidates(
    tmp_path: Path, move: str, now_conflicts: bool
) -> None:
    async def assign(ledger: Ledger, n: int) -> list[object]:
        result = await ledger.execute(
            "orchestrator",
            "lane_start",
            f"start-{n}",
            {"lane": f"lane-{n}", "worker": "worker1", "branch": f"work/{n}", "work_items": []},
        )
        return result.result.get("textual_conflicts", [])

    mirror = Mirror()
    old = MAIN_SHA if move == "tip" else sha(1)
    mirror.collisions = {sha(77) if now_conflicts else old}
    async with board(tmp_path, mirror) as ledger:
        await ledger.run("system", project_pulls)
        if move == "outside-train":
            await ledger.train_submit("clerk", INDEPENDENT)
        while await ledger.refresh_conflicts():
            pass
        original = set(mirror.calls)
        assert (sha(1), MAIN_SHA) in original
        assert (sha(1), sha(2)) in original
        if move != "head":
            assert bool(await assign(ledger, 2)) != now_conflicts

    async with board(tmp_path) as ledger:
        if move == "tip":
            await ledger.run("system", lambda u: project_pulls(u, tip=sha(77)))
        else:
            pull = replace(PULL, number=1, head_sha=sha(77), branch="work/1")
            await ledger.run("system", lambda u: u.save_pull_request(pull))
        assert not await ledger.refresh_conflicts()

    mirror.calls.clear()
    async with board(tmp_path, mirror) as ledger:
        # Assignment itself refreshes ownership, so inspect the startup transaction first.
        before = await details(ledger, 1)
        for row in before:
            moved = move != "tip" or "tip" in row
            assert row["result"] == ("unknown" if moved else "clean")
        assert not await items(ledger, WARNING)
        if move != "head":  # Keep the original reproduction free of assignment writes.
            assert not await assign(ledger, 2)
        await ledger.refresh_conflicts()
        assert sorted(mirror.calls) == sorted(
            (a.replace(old, sha(77)), b.replace(old, sha(77))) for a, b in original if old in (a, b)
        )
        after = await details(ledger, 1)
        for row in after:
            collision = now_conflicts and (move != "tip" or "tip" in row)
            assert row["result"] == ("conflict" if collision else "clean")
        advice = await assign(ledger, 1)
        warnings = await items(ledger, WARNING, "worker:worker1")
        by_lane = {w.context["lane"]: w.context["comparisons"] for w in warnings}
        assert by_lane.get("lane-1", []) == advice
        assert len(advice) == sum(row["result"] == "conflict" for row in after)
        if move != "head":
            assert bool(by_lane.get("lane-2")) == now_conflicts
            assert await assign(ledger, 2) == by_lane.get("lane-2", [])


@pytest.mark.parametrize("advanced", [False, True])
async def test_queue_only_collision_prompts_each_waiter_once_after_observation(
    tmp_path: Path,
    advanced: bool,
) -> None:
    mirror = Mirror()
    mirror.collisions = {FIRST.candidate_sha}
    double = QueueDouble()
    async with project(tmp_path) as queue:
        await project_pulls(queue.uow)
        for n in (3, 4):
            await queue.uow.save_lane(Lane(f"waiting-{n}", f"worker{n - 2}", (), f"work/{n}"))

    async with board(tmp_path, mirror) as ledger:
        await ledger.train_submit("clerk", FIRST)
        await ledger.train_result("clerk", FIRST, PASS)
        while await ledger.refresh_conflicts():
            pass
        warnings = await items(ledger, WARNING)
        assert {w.context["lane"] for w in warnings} == {"waiting-3", "waiting-4", None}
        assert all(
            row["candidate"] == FIRST.candidate_sha
            for warning in warnings
            for row in warning.context["comparisons"]
        )

    async with board(tmp_path, mirror) as ledger:
        assert await items(ledger, WARNING)
        verdict = await ledger.train_gate("clerk", FIRST)
        assert verdict.verdict == "MERGE"
        assert await ledger.train_gate("clerk", FIRST, fixture=double) == verdict

    actual_tip = sha(222) if advanced else double.tip

    async def observe(uow: UnitOfWork) -> None:
        for member in FIRST.members:
            pull = await uow.pull_request(REPO, member.pr)
            assert pull
            await uow.save_pull_request(replace(pull, state="merged", merge_commit_sha=double.tip))
        await uow.save_github_resource(
            REPO,
            MAIN,
            "",
            GitHubResource((), attributes={"branch": BRANCH, "head_sha": actual_tip}, as_of=NOW),
        )

    if advanced:
        async with board(tmp_path, mirror) as ledger:
            await ledger.run("system", lambda uow: project_pulls(uow, tip=actual_tip))
            assert not await items(ledger, REMERGE)
    mirror.landed.add((double.tip, actual_tip))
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

    def receipts() -> list[tuple[int, int, str]]:
        with closing(sqlite3.connect(tmp_path / "test.db")) as db:
            return db.execute(
                "SELECT waiting, blocker, sha FROM conflict_landings ORDER BY waiting"
            ).fetchall()

    original = receipts()
    assert [(n, sha) for n, _, sha in original] == [(n, double.tip) for n in (3, 4)]
    async with board(tmp_path) as ledger:
        await ledger.run("system", observe)
    async with board(tmp_path, mirror) as ledger:
        await ledger.run("system", observe)
        await ledger.refresh_conflicts()
        assert not await items(ledger, REMERGE)
        observed = [e for e in await ledger.events_after(0) if e.kind == MERGE_OBSERVED]
        assert len(observed) == 2
        assert {event.fields["classification"] for event in observed} == {"gated"}
        assert not (await ledger.train_status("clerk"))["active"]
        detail = await ledger.train_status("clerk", candidate_sha=FIRST.candidate_sha)
        assert detail["state"] == "landed"
        assert detail["result"] == asdict(PASS)
    assert receipts() == original


async def test_default_small_github_project_keeps_head_command_and_no_train_work(
    tmp_path: Path,
) -> None:
    async with project(tmp_path) as queue:
        await project_pulls(queue.uow)
    async with board(tmp_path, enabled=False) as ledger:
        with pytest.raises(LedgerError, match="disabled"):
            await ledger.train_submit("clerk", FIRST)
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


@pytest.mark.parametrize(
    "settings",
    [
        "train_max_size = 1",
        "train_max_depth = 1",
        "train_max_size = 0\ntrain_max_depth = 2",
        "train_max_size = 1\ntrain_max_depth = true",
        'train_max_size = "1"\ntrain_max_depth = 2',
    ],
)
def test_train_settings_require_two_positive_integers(tmp_path: Path, settings: str) -> None:
    path = write_config(tmp_path)
    path.write_text(path.read_text() + f'[projects.demo.github]\nrepository = "{REPO}"\n')
    assert load_config(path, {}).github["demo"].train_limits is None
    path.write_text(path.read_text() + settings)
    with pytest.raises(ConfigError, match="train_max_size"):
        load_config(path, {})


@pytest.mark.parametrize("transport", ["http", "stdio"])
@pytest.mark.parametrize("controller", [False, True])
async def test_authenticated_advice_only_on_both_transports(
    local_plotroom: LocalPlotroom,
    transport: str,
    controller: bool,
) -> None:
    path = local_plotroom.config
    path.write_text(
        path.read_text().replace("fixture/project", REPO)
        + f"""
train_max_size = 2
train_max_depth = 3
min_checks = 1
ci_workflow = "ci.yml"
controller_merges = {str(controller).lower()}
"""
    )
    confirmed: list[int] = []

    async def confirm(snapshot: GateSnapshot) -> GateSnapshot:
        assert snapshot.pull
        confirmed.append(snapshot.pull.number)
        return replace(snapshot, pull_cursor=None)

    async with local_plotroom.serve() as (endpoint, ledger):
        ledger.confirm_merge_gate = confirm
        await ledger.set_github_error(None)
        await ledger.run("system", project_pulls)
        assert ledger.train_limits == LIMITS
        pins = asdict(FIRST)
        report = {"train": pins, "passed": True, "result_id": "fixture-pass"}
        async with tools(endpoint, transport, token=endpoint.worker) as worker:
            await worker("train_submit", train=pins, error="forbidden")
            await worker("train_result", **report, error="forbidden")
            await worker("train_status", error="forbidden")
            await worker("train_gate", train=pins, error="forbidden")
        async with tools(endpoint, transport, token=local_plotroom.other_tokens[0]) as clerk:
            assert (await clerk("train_submit", train=pins))["state"] == "pending"
            assert (await clerk("train_gate", train=pins))["verdict"] == "REFUSE"
            assert not confirmed
            assert (await clerk("merge_gate", pr=1))["verdict"] == "REFUSE"
            assert (await clerk("train_result", **report))["state"] == "passed"
            await clerk(
                "train_result",
                train=asdict(replace(FIRST, members=FIRST.members[::-1])),
                passed=True,
                result_id="fixture-pass",
                error="conflict",
            )
            assert (await clerk("train_status"))["active"] == [FIRST.candidate_sha]
            detail = await clerk("train_status", candidate_sha=FIRST.candidate_sha)
            assert detail["result"]["result_id"] == "fixture-pass"
            assert detail["pins"]["members"] == list(pins["members"])
            verdict = await clerk("train_gate", train=pins)
            assert verdict["verdict"] == "MERGE"
            assert verdict["pins"]["base_sha"] == MAIN_SHA
            assert verdict["pins"]["candidate_sha"] == FIRST.candidate_sha
            assert confirmed == [1, 2]
        await ledger.refresh_merge_controller()
        assert not any(i.context["number"] in (1, 2) for i in await items(ledger, MERGE_READY))
        assert not await ledger.pending_actions(after=0, skip_branch_updates=False)
        assert not any(e.kind == MERGE_STAGED for e in await ledger.events_after(0))


async def test_confirm_rechecks_freeze_member_and_stale_offer(tmp_path: Path) -> None:
    async with board(tmp_path) as ledger:
        await ledger.run("system", project_pulls)
        await ledger.train_submit("clerk", FIRST)
        await ledger.train_result("orchestrator", FIRST, PASS)
        double = QueueDouble()

        async def freeze(snapshot: GateSnapshot) -> GateSnapshot:
            await ledger.execute("orchestrator", "freeze", "freeze", {"reason": "deploy"})
            return snapshot

        ledger.confirm_merge_gate = freeze
        verdict = await ledger.train_gate("clerk", FIRST, fixture=double)
        assert verdict.reasons[0].code == "deploy_window"
        await ledger.execute("orchestrator", "unfreeze", "resume", {})
        assert not any(i.context["number"] in (1, 2) for i in await items(ledger, MERGE_READY))

        async def changed(snapshot: GateSnapshot) -> GateSnapshot:
            assert snapshot.pull
            return replace(snapshot, pull=replace(snapshot.pull, head_sha=sha(99)))

        ledger.confirm_merge_gate = changed
        assert (await ledger.train_gate("clerk", FIRST, fixture=double)).verdict == "REFUSE"
        assert not double.writes
        await ledger.run("system", lambda uow: project_pulls(uow, tip=sha(999)))
        assert (await ledger.merge_gate("orchestrator", 1)).reasons[0].code == "train_member"
        assert (await ledger.train_status("orchestrator"))["waiting"] == [1, 2]
        assert not any(i.context["number"] in (1, 2) for i in await items(ledger, MERGE_READY))


async def test_ancestor_failure_withdraws_only_its_stack_across_restart(tmp_path: Path) -> None:
    mirror = Mirror()
    mirror.collisions = {SECOND.candidate_sha, INDEPENDENT.candidate_sha}
    async with board(tmp_path, mirror) as ledger:
        await ledger.run("system", project_pulls)
        for train in (FIRST, SECOND, THIRD, INDEPENDENT):
            await ledger.train_submit("clerk", train)
        await ledger.train_result("clerk", SECOND, PASS)
        while await ledger.refresh_conflicts():
            pass
        expected = {SECOND.candidate_sha, INDEPENDENT.candidate_sha}
        assert await queue_conflicts(ledger) == expected
        before = await ledger.train_status("clerk")
        for excess in (pins(201, 6, 7, 8), pins(202, 6, parent=THIRD)):
            with pytest.raises(LedgerError, match="exceeds"):
                await ledger.train_submit("clerk", excess)
    async with board(tmp_path, mirror) as ledger:
        assert await ledger.train_status("clerk") == before
        assert await queue_conflicts(ledger) == expected
        await ledger.train_result("clerk", FIRST, TrainResult("failure", False, 2))
        assert await queue_conflicts(ledger) == {INDEPENDENT.candidate_sha}
    async with board(tmp_path, mirror) as ledger:
        await ledger.train_result("clerk", FIRST, TrainResult("failure", False, 2))
        assert await queue_conflicts(ledger) == {INDEPENDENT.candidate_sha}
        assert (await ledger.train_status("clerk"))["waiting"] == [1, 3, 4]
        assert (await ledger.train_gate("clerk", SECOND)).verdict == "REFUSE"
        [review] = await items(ledger, TRAIN_REVIEW.name)
        assert review.role == "orchestrator"


async def queue_conflicts(ledger: Ledger) -> set[str]:
    gate = asdict(await ledger.merge_gate("clerk", 8))
    return {
        row["candidate"]
        for row in gate["textual_conflicts"]["comparisons"]
        if row["result"] == "conflict" and "candidate" in row
    }


async def test_enterprise_train_reuses_scale_projection_and_pinned_confirmations(
    tmp_path: Path,
) -> None:
    host = Host(150)
    async with rig(tmp_path, host, train_limits=LIMITS) as poll:
        await poll.cycle()
        host.measure(COLD)
        members = tuple(TrainMember(n, host.repo.pulls[n].head) for n in (2, 149))
        train = TrainPins(ENTERPRISE_TIP, sha(1001), members)
        await poll.ledger.train_submit("clerk", train)
        await poll.ledger.train_result("orchestrator", train, PASS)
        host.individual.clear()
        assert (await poll.ledger.train_gate("clerk", train)).verdict == "MERGE"
        assert host.individual == {2, 149}
        assert await poll.verdict(149) == "REFUSE"
        assert await poll.verdict(150) == "MERGE"
        host.repo.pulls[149].threads = 1
        verdict = await poll.ledger.train_gate("clerk", train)
        assert verdict.verdict == "REFUSE"
        assert verdict.pr == 149


async def test_live_main_turns_red_between_unmarked_and_marked_member(tmp_path: Path) -> None:
    async with board(tmp_path) as ledger:
        await ledger.run("system", project_pulls)
        await ledger.train_submit("clerk", FIRST)
        await ledger.train_result("clerk", FIRST, PASS)
        double = QueueDouble()

        async def confirm(snapshot: GateSnapshot) -> GateSnapshot:
            assert snapshot.pull
            assert snapshot.labels
            if snapshot.pull.number == 1:
                return snapshot
            labels = replace(
                snapshot.labels,
                attributes={
                    **snapshot.labels.attributes,
                    "labels": {FIX: "editor"},
                    "label_provenance": {
                        FIX: {"login": "editor", "actor_type": "User", "event_id": 1}
                    },
                },
            )
            return replace(
                snapshot, labels=labels, main_ci=main(record(2, "startup_failure", sha=MAIN_SHA))
            )

        ledger.confirm_merge_gate = confirm
        verdict = await ledger.train_gate("orchestrator", FIRST, fixture=double)
        assert verdict.verdict == "REFUSE"
        assert not double.writes


async def test_reenable_train_tracking_withdraws_persisted_offers(tmp_path: Path) -> None:
    async with board(tmp_path) as ledger:
        await ledger.run("system", project_pulls)
        await ledger.train_submit("clerk", FIRST)
    async with board(tmp_path, enabled=False) as ledger:
        await ledger.refresh_merge_controller()
        assert any(i.context["number"] == 1 for i in await items(ledger, MERGE_READY))
    async with board(tmp_path, deferred=True) as ledger:
        assert not any(i.context["number"] in (1, 2) for i in await items(ledger, MERGE_READY))


async def test_ignored_result_cannot_be_rebound_after_restart(tmp_path: Path) -> None:
    async with project(tmp_path) as queue:
        await stack(queue)
        await queue.record("clerk", FIRST, TrainResult("fail", False, 2))
        await queue.record("clerk", SECOND, PASS)
    async with project(tmp_path) as queue:
        child = await queue.record("clerk", SECOND, PASS)
        assert child.state == "discarded"
        assert child.result is None
        with pytest.raises(LedgerError, match="identity"):
            await queue.record("clerk", INDEPENDENT, PASS)
