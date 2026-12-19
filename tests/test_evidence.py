"""Versioned work-item proof on the project's own SQLite transaction and board."""

import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from fakes import FixedClock
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.core.catalog import build_catalog, register_evidence
from plotroom.core.events import LedgerError
from plotroom.core.evidence import (
    GAP,
    MISSING,
    REQUEST,
    Check,
    Evidence,
    EvidencePolicy,
    Receipt,
    Release,
    Requirements,
    parse_requirements,
    read_requirements,
)
from plotroom.core.lanes import Lane
from plotroom.core.next_items import ack
from plotroom.core.unit_of_work import UnitOfWork
from plotroom.ports.work_items import MAX_WORK_ITEM_BODY_BYTES, WorkItem

POLICY = EvidencePolicy(
    "demo",
    ("v9", "v10", "next"),
    {"test": "ship", "prod": "deploy"},
    frozenset({"author", "tests", "bench", "verify", "ship", "deploy", "other", "new"}),
)
LOCAL = Check("unit", "local", "test-suite", None)
TEST = Check("measure", "test", "timing", "v9")
PROD = Check("measure", "prod", "audit", "v10")
PLAN = Requirements("#17", 1, (LOCAL, TEST, PROD))
BUILD = Lane("build", "author", ("#17",), "feature")
UNIT = Receipt("demo", "#17", 1, "unit", "local", "tests", 1, True, "run/1")
TIMING = Receipt("demo", "#17", 1, "measure", "test", "bench", 1, True, "run/2", "v9")
AUDIT = Receipt("demo", "#17", 1, "measure", "prod", "verify", 1, True, "run/3", "v10")
STAGED = Release("demo", "test", "ship", "v9", True)
LIVE = Release("demo", "prod", "deploy", "v10", True)


def block(checks: tuple[Check, ...] = PLAN.checks) -> str:
    data = {"work_item": "#17", "version": 1, "checks": [asdict(c) for c in checks]}
    return f"Ticket\n```plotroom-evidence\n{json.dumps(data)}\n```\n"


def test_structured_definition_is_explicit_unique_and_bound_to_the_item() -> None:
    assert parse_requirements("#17", block()) == PLAN
    assert parse_requirements("#17", "plain prose") is None
    for body in (
        block() + block(),
        block().replace('"version": 1', '"version": 1, "version": 2'),
        block().replace('"version": 1', '"version": true'),
        block().replace('"version": 1', '"version": 0'),
        block().replace('"kind":', '"unexpected": 1, "kind":'),
        block().replace('"minimum_release": null', '"minimum_release": "v9"'),
        block().replace('"minimum_release": "v9"', '"minimum_release": null'),
        block().replace('"route": "audit"', '"route": ""'),
        block().replace('"#17"', '"#18"'),
        block().replace("]}", ""),
        block()[:-4],
        block(()),
        block((TEST, replace(TEST, route="audit"))),
        "x" * (MAX_WORK_ITEM_BODY_BYTES + 1),
    ):
        with pytest.raises(LedgerError, match=r"."):
            parse_requirements("#17", body)


class Source:
    async def ready_items(self) -> tuple[WorkItem, ...]:
        pytest.fail("a tracked ticket need not still be ready")

    async def body(self, ref: str) -> str | None:
        return block() if ref == "#17" else None


async def test_source_read_is_independent_of_assignments() -> None:
    assert await read_requirements(Source(), "#17") == PLAN
    with pytest.raises(LedgerError, match="not found"):
        await read_requirements(Source(), "#missing")


@pytest.fixture
async def project(tmp_path: Path) -> Path:
    store = SqliteStore("demo", tmp_path)
    try:
        await store.migrate()
    finally:
        await store.close()
    async with session(tmp_path) as e:
        await e.uow.save_lane(BUILD)
        for lane in ("tests", "bench", "verify", "ship", "deploy", "other"):
            await e.uow.save_lane(Lane(lane, lane, (), lane))
        await e.uow.save_route("test-suite", "tests")
        await e.uow.save_route("timing", "bench")
        await e.uow.save_route("audit", "verify")
    return tmp_path


@asynccontextmanager
async def session(
    root: Path, role: str = "orchestrator", policy: EvidencePolicy = POLICY
) -> AsyncGenerator[Evidence]:
    store = SqliteStore("demo", root)
    catalog = register_evidence(build_catalog(policy.workers), policy)
    try:
        async with store.transaction() as tx:
            uow = UnitOfWork(tx, catalog.events, FixedClock(), role=role, items=catalog.items)
            yield Evidence(uow, uow.evidence, policy)
    finally:
        await store.close()


async def observe(root: Path, release: Release) -> bool:
    async with session(root, f"worker:{release.lane}") as e:
        return await e.observe(release)


async def report(root: Path, receipt: Receipt) -> None:
    async with session(root, f"worker:{receipt.lane}") as e:
        await e.record(receipt)


async def test_mixed_matrix_restart_and_complete_proof(project: Path) -> None:
    async with session(project) as e:
        await e.uow.replace_work_items((WorkItem("#17", "ticket"),))
        await e.track(PLAN)
        await e.uow.replace_work_items(())
        status = await e.status("#17")
        assert status["state"] == "needs_evidence"
        assert [row["owner"] for row in status["checks"]] == ["tests", "bench", "verify"]
        [local] = await e.uow.active_items(REQUEST.name)
        assert local.role == "worker:tests"
        assert local.context["environment"] == "local"
        await ack(e.uow, {"item": local.id})
    assert not await observe(project, replace(LIVE, succeeded=False))
    assert not await observe(project, replace(LIVE, release="abcdef"))
    assert await observe(project, replace(LIVE, release="v9"))
    assert await observe(project, STAGED)
    async with session(project) as e:
        await e.reconcile()
        requests = await e.uow.active_items(REQUEST.name)
        assert len(requests) == 2
        [bench] = [item for item in requests if item.role == "worker:bench"]
        assert bench.context["release"] == "v9"
        saved = await e.uow.find_item(local.id)
        assert saved is not None
        assert saved.state == "snoozed"
    assert await observe(project, replace(STAGED, release="next"))
    assert await observe(project, LIVE)
    assert not await observe(project, LIVE)
    assert not await observe(project, replace(LIVE, release="v9"))
    async with session(project) as e:
        await e.reconcile()
        assert await e.uow.find_item(bench.id) == bench
        assert {i.role for i in await e.uow.active_items(REQUEST.name)} == {
            "worker:tests",
            "worker:bench",
            "worker:verify",
        }
    await report(project, UNIT)
    await report(project, TIMING)
    async with session(project) as e:
        assert (await e.status("#17"))["state"] == "needs_evidence"
        [request] = await e.uow.active_items(REQUEST.name)
        assert request.role == "worker:verify"
    await report(project, AUDIT)
    async with session(project) as e:
        status = await e.status("#17")
        assert status["state"] == "passed"
        receipt = status["checks"][2]["receipt"]
        assert (receipt["role"], receipt["reference"], receipt["release"]) == (
            "worker:verify",
            "run/3",
            "v10",
        )
        assert receipt["observed_at"]
        assert not await e.uow.active_items(REQUEST.name)
        assert await e.uow.find_lane("build") == BUILD
        assert not await e.uow.ready_work_items()


async def test_failure_after_pass_survives_replay_and_returns_to_assignment(project: Path) -> None:
    async with session(project) as e:
        await e.track(replace(PLAN, checks=(LOCAL,)))
    await report(project, UNIT)
    failure = replace(UNIT, sequence=3, passed=False, reason="regression", reference="run/4")
    await report(project, failure)
    async with session(project) as e:
        [gap] = await e.uow.active_items(GAP.name)
        assert gap.role == "worker:author"
        assert gap.context["lane"] == "build"
        assert (gap.context["reason"], gap.context["reference"]) == ("regression", "run/4")
    await report(project, failure)
    for invalid in (UNIT, replace(UNIT, sequence=3)):
        with pytest.raises(LedgerError, match="sequence"):
            await report(project, invalid)
    async with session(project) as e:
        await e.reconcile()
        assert await e.uow.active_items(GAP.name) == [gap]
        assert (await e.status("#17"))["state"] == "gap"
        await e.uow.save_lane(replace(BUILD, state="archived"))
        await e.reconcile()
        [missing] = await e.uow.active_items(GAP.name)
        assert missing.role == "orchestrator"
        await e.uow.save_lane(Lane("repair", "new", ("#17",), "repair"))
        await e.reconcile()
        [moved] = await e.uow.active_items(GAP.name)
        assert moved.role == "worker:new"
    await report(project, replace(UNIT, sequence=4))
    async with session(project) as e:
        assert not await e.uow.active_items(GAP.name)
        assert (await e.status("#17"))["state"] == "passed"


async def test_supersession_and_missing_or_changed_owners(project: Path) -> None:
    assert await observe(project, STAGED)
    async with session(project) as e:
        await e.track(PLAN)
        await e.uow.save_route("timing", "other")
        await e.reconcile()
        assert {i.role for i in await e.uow.active_items(REQUEST.name)} == {
            "worker:tests",
            "worker:other",
        }
        await e.uow.save_route("timing", "absent")
        await e.reconcile()
        [missing] = await e.uow.active_items(MISSING.name)
        assert missing.role == "orchestrator"
        assert missing.context["route"] == "timing"
    with pytest.raises(LedgerError, match="owner"):
        await report(project, TIMING)
    await report(project, UNIT)
    async with session(project) as e:
        v2 = replace(PLAN, version=2, checks=(LOCAL,))
        await e.track(v2)
        await e.track(v2)
        assert (await e.status("#17"))["state"] == "needs_evidence"
        assert not await e.uow.active_items(MISSING.name)
        [request] = await e.uow.active_items(REQUEST.name)
        assert request.context["version"] == 2
        for obsolete in (PLAN, replace(PLAN, version=2)):
            with pytest.raises(LedgerError, match="version"):
                await e.track(obsolete)
    with pytest.raises(LedgerError, match="version"):
        await report(project, UNIT)


async def test_foreign_unknown_and_unbound_facts_do_not_count(project: Path) -> None:
    async with session(project) as e:
        await e.track(PLAN)
    assert await observe(project, LIVE)
    for invalid in (
        replace(AUDIT, project="other"),
        replace(AUDIT, lane="other"),
        replace(AUDIT, environment="test"),
        replace(AUDIT, kind="unknown"),
        replace(AUDIT, version=2),
        replace(AUDIT, release="v9"),
        replace(AUDIT, release="v99"),
        replace(AUDIT, release=None),
        replace(AUDIT, release="next"),
        replace(UNIT, release="v10"),
    ):
        with pytest.raises(LedgerError, match=r"."):
            await report(project, invalid)
    for bad in (replace(LIVE, project="other"), replace(LIVE, lane="ship")):
        with pytest.raises(LedgerError, match=r"."):
            await observe(project, bad)
    async with session(project, "worker:other") as e:
        with pytest.raises(LedgerError, match=r"."):
            await e.observe(LIVE)
        with pytest.raises(LedgerError, match=r"."):
            await e.record(AUDIT)
    async with session(project) as e:
        status = await e.status("#17")
        assert all(row["receipt"] is None for row in status["checks"])


def test_receipts_require_provenance_and_monotone_integer_sequences() -> None:
    with pytest.raises(LedgerError, match="sequence"):
        replace(AUDIT, sequence=0)
    with pytest.raises(LedgerError, match="reference"):
        replace(AUDIT, reference="")
    with pytest.raises(LedgerError, match="reason"):
        replace(AUDIT, passed=False)


async def test_observed_release_and_policy_changes_on_restart(project: Path) -> None:
    async with session(project) as e:
        await e.track(replace(PLAN, checks=(TEST,)))
    with pytest.raises(LedgerError, match="unobserved"):
        await report(project, TIMING)
    assert await observe(project, STAGED)
    assert await observe(project, replace(STAGED, release="next"))
    # The first release remains valid even though a later one was seen.
    await report(project, TIMING)
    async with session(project) as e:
        assert (await e.status("#17"))["state"] == "passed"
        await e.track(replace(PLAN, work_item="#18", checks=(TEST,)))
    for sources in ({}, {"test": "deploy"}):
        policy = replace(POLICY, sources=sources)
        async with session(project, policy=policy) as e:
            await e.reconcile()
            assert (await e.status("#17"))["state"] == "needs_evidence"
            assert not await e.uow.active_items(REQUEST.name)
        async with session(project, "worker:bench", policy) as e:
            with pytest.raises(LedgerError, match="unobserved"):
                await e.record(TIMING)
    async with session(project, policy=replace(POLICY, order=("next", "v9"))) as e:
        await e.reconcile()
        [request] = await e.uow.active_items(REQUEST.name)
        assert request.context["work_item"] == "#18"
        assert request.context["release"] == "v9"


async def test_stale_release_cannot_correct_a_newer_failure(project: Path) -> None:
    async with session(project) as e:
        await e.track(replace(PLAN, checks=(TEST,)))
    assert await observe(project, STAGED)
    assert await observe(project, replace(STAGED, release="v10"))
    await report(project, replace(TIMING, passed=False, release="v10", reason="failed"))
    with pytest.raises(LedgerError, match="older release"):
        await report(project, replace(TIMING, sequence=2))
    async with session(project) as e:
        assert (await e.status("#17"))["state"] == "gap"
        assert len(await e.uow.active_items(GAP.name)) == 1


async def test_one_release_only_opens_new_current_requests(project: Path) -> None:
    early = replace(PROD, minimum_release="v9")
    late = replace(PROD, kind="load", route="timing", minimum_release="next")
    async with session(project) as e:
        assert (await e.status("#20"))["state"] == "untracked"
        await e.track(Requirements("#17", 1, (early, late)))
        await e.track(Requirements("#18", 1, (early,)))
        await e.track(Requirements("#18", 2, (replace(PROD, route="timing"),)))
        await e.track(Requirements("#19", 1, (PROD, TEST)))
    assert await observe(project, replace(LIVE, release="v9"))
    await report(project, replace(AUDIT, release="v9"))
    assert not await observe(project, replace(LIVE, environment="unused"))
    async with session(project) as e:
        assert not await e.uow.active_items(REQUEST.name)
    assert await observe(project, LIVE)
    async with session(project) as e:
        requests = await e.uow.active_items(REQUEST.name)
        assert len(requests) == 2
        assert {
            (i.context["work_item"], i.context["version"], i.role, i.context["environment"])
            for i in requests
        } == {("#18", 2, "worker:bench", "prod"), ("#19", 1, "worker:verify", "prod")}
        await e.uow.save_lane(Lane("bench", "bench", (), "bench", state="archived"))
        await e.reconcile()
        [missing] = await e.uow.active_items(MISSING.name)
        assert missing.context["work_item"] == "#18"
        [remaining] = await e.uow.active_items(REQUEST.name)
        assert remaining.role == "worker:verify"
    with pytest.raises(LedgerError, match="current worker"):
        await report(project, replace(AUDIT, work_item="#18", version=2, lane="bench"))


async def test_ambiguous_assignments_escalate_and_changes_roll_back_together(project: Path) -> None:
    async with session(project) as e:
        await e.uow.save_lane(Lane("second", "other", ("#17",), "second"))
        await e.track(replace(PLAN, checks=(LOCAL,)))

    async def interrupt() -> None:
        async with session(project, "worker:tests") as e:
            await e.record(UNIT)
            raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError, match="interrupted"):
        await interrupt()
    async with session(project) as e:
        assert (await e.status("#17"))["state"] == "needs_evidence"
        assert len(await e.uow.active_items(REQUEST.name)) == 1
    await report(project, replace(UNIT, passed=False, reason="regression"))
    async with session(project) as e:
        [gap] = await e.uow.active_items(GAP.name)
        assert gap.role == "orchestrator"
        assert gap.context["lane"] is None
        assert not await e.uow.active_items(REQUEST.name)


async def test_default_small_project_keeps_checklist_run_and_route(tmp_path: Path) -> None:
    from test_checklist_lifecycle import LANE, STEPS, lane_snapshot, prepare
    from test_trigger_actions import open_ledger

    async with open_ledger(tmp_path, FixedClock()) as ledger:
        await prepare(ledger, STEPS[:1])
        before = (await lane_snapshot(ledger, LANE))["checklist"]
        route = {"action_kind": "smoke", "lane": LANE}
        await ledger.execute("orchestrator", "route", "assign", route)
        lookup = await ledger.execute(
            "orchestrator", "route_request", "lookup", {"action_kind": "smoke"}
        )
        assert lookup.result == route
        await ledger.execute(
            "worker:desktop",
            "run_report",
            "observed",
            {"lane": LANE, "run_id": "sample", "state": "succeeded"},
        )
        events = await ledger.events_after(0, limit=50)
        [run] = [event for event in events if event.kind == "run.status"]
        assert run.fields == {"run_id": "sample", "state": "succeeded", "finished": True}
        assert (await lane_snapshot(ledger, LANE))["checklist"] == before
        assert not (await ledger.read_board("orchestrator"))[1]
        assert not any("evidence" in event.kind for event in events)


async def test_pass_does_not_complete_checklist_or_authorize_actions(project: Path) -> None:
    from plotroom.core.checklists import Checklist, ChecklistStep

    source = Source()
    original = await source.body("#17")
    definition = await read_requirements(source, "#17")
    assert definition
    checklist = Checklist(
        "build",
        1,
        "sample/project",
        "feature",
        17,
        "a" * 40,
        "active",
        (ChecklistStep("confirm release", "author", "check/17"),),
    )
    async with session(project) as e:
        await e.uow.save_checklist(checklist)
        await e.uow.set_deploy_freeze("manual hold")
        await e.track(definition)
    await observe(project, STAGED)
    await observe(project, LIVE)
    for receipt in (UNIT, TIMING, AUDIT):
        await report(project, receipt)
    async with session(project) as e:
        assert (await e.status("#17"))["state"] == "passed"
        assert await e.uow.find_lane("build") == BUILD
        assert await e.uow.find_checklist("build") == checklist
        assert await e.uow.deploy_freeze() == "manual hold"
    assert await source.body("#17") == original
    store = SqliteStore("demo", project)
    try:
        assert not await store.list_decisions(None)
        assert await store.pending_action() is None
    finally:
        await store.close()


async def test_gap_uses_the_new_assignment_after_checklist_completion(project: Path) -> None:
    from plotroom.core.checklists import Checklist

    policy = replace(POLICY, repository="sample/project")
    async with session(project, policy=policy) as e:
        await e.track(replace(PLAN, checks=(LOCAL,)))
        await e.uow.save_checklist(
            Checklist("build", 1, "sample/project", "feature", 17, "a" * 40, "active", ())
        )
        await e.uow.save_lane(Lane("repair", "other", ("sample/project#17",), "repair"))
    async with session(project, "worker:tests", policy) as e:
        await e.record(replace(UNIT, passed=False, reason="failure"))
        [gap] = await e.uow.active_items(GAP.name)
        assert gap.context["lane"] == "repair"
        assert gap.role == "worker:other"


async def test_removed_worker_cannot_own_requests_or_submit_proof(project: Path) -> None:
    async with session(project) as e:
        await e.track(replace(PLAN, checks=(LOCAL,)))
    updated = replace(POLICY, workers=POLICY.workers - {"tests"})
    async with session(project, policy=updated) as e:
        await e.reconcile()
        assert not await e.uow.active_items(REQUEST.name)
        [missing] = await e.uow.active_items(MISSING.name)
        assert missing.role == "orchestrator"
    async with session(project, "worker:tests", updated) as e:
        with pytest.raises(LedgerError, match="current worker"):
            await e.record(UNIT)


async def test_replay_after_rerouting_leaves_only_the_new_owner_request(project: Path) -> None:
    async with session(project) as e:
        await e.track(replace(PLAN, checks=(TEST,)))
    assert await observe(project, STAGED)
    async with session(project) as e:
        [old] = await e.uow.active_items(REQUEST.name)
        await ack(e.uow, {"item": old.id})
        await e.uow.save_route("timing", "other")
        await e.reconcile(route="timing")
        [new] = await e.uow.active_items(REQUEST.name)
        assert new.role == "worker:other"
        assert new.state == "open"
        assert new.id != old.id
    assert not await observe(project, STAGED)
    async with session(project) as e:
        assert await e.uow.active_items(REQUEST.name) == [new]
        retired = await e.uow.find_item(old.id)
        assert retired is not None
        assert retired.state == "closed"
    with pytest.raises(LedgerError, match="owner"):
        await report(project, TIMING)
    await report(project, replace(TIMING, lane="other"))


async def test_new_version_cannot_inherit_even_an_identical_pass(project: Path) -> None:
    first = Requirements("#17", 1, (LOCAL,))
    async with session(project) as e:
        await e.track(first)
    await report(project, UNIT)
    async with session(project) as e:
        assert (await e.status("#17"))["state"] == "passed"
        await e.track(replace(first, version=2, checks=(LOCAL, TEST)))
        status = await e.status("#17")
        assert status["state"] == "needs_evidence"
        assert [row["receipt"] for row in status["checks"]] == [None, None]
    with pytest.raises(LedgerError, match="version"):
        await report(project, replace(UNIT, sequence=2))
    assert await observe(project, STAGED)
    await report(project, replace(TIMING, version=2))
    async with session(project) as e:
        assert (await e.status("#17"))["state"] == "needs_evidence"
        [request] = await e.uow.active_items(REQUEST.name)
        assert request.context["version"] == 2
        assert request.role == "worker:tests"


async def test_pass_is_bound_to_the_routed_lane(project: Path) -> None:
    async with session(project) as e:
        await e.track(replace(PLAN, checks=(LOCAL,)))
    await report(project, UNIT)
    async with session(project) as e:
        await e.uow.save_route("test-suite", "other")
        await e.reconcile(route="test-suite")
        status = await e.status("#17")
        assert status["state"] == "needs_evidence"
        assert status["checks"][0]["receipt"]["lane"] == "tests"
        [request] = await e.uow.active_items(REQUEST.name)
        assert request.role == "worker:other"
        assert request.context["previous_sequence"] == 1
    await report(project, replace(UNIT, lane="other", sequence=2))
    async with session(project) as e:
        assert (await e.status("#17"))["state"] == "passed"


async def test_disabled_project_withdraws_old_requests_and_exposes_no_evidence_kinds(
    project: Path,
) -> None:
    from plotroom.core.ledger import Ledger

    async with session(project) as e:
        await e.track(PLAN)
        assert await e.uow.active_items(REQUEST.name)
    store = SqliteStore("demo", project)
    catalog = build_catalog()
    ledger = Ledger(store, catalog, FixedClock())
    ledger.start()
    try:
        await ledger.initialize_overlaps()
        assert not (await ledger.read_board("orchestrator"))[1]
        assert REQUEST.name not in catalog.items
        assert not any(name.startswith("evidence_") for name in catalog.commands.names)
        with pytest.raises(LedgerError, match="disabled"):
            await ledger.evidence_status("orchestrator", "#17")
    finally:
        await ledger.stop()
        await store.close()


async def test_writer_redirects_requests_on_route_and_lane_changes(project: Path) -> None:
    from plotroom.core.ledger import Ledger

    store = SqliteStore("demo", project)
    ledger = Ledger(store, register_evidence(build_catalog(POLICY.workers), POLICY), FixedClock())
    ledger.evidence_source = Source()
    ledger.start()
    try:
        await ledger.execute("orchestrator", "evidence_sync", "sync", {"work_item": "#17"})
        await ledger.execute(
            "orchestrator", "route", "move", {"action_kind": "test-suite", "lane": "incoming"}
        )
        assert not (await ledger.read_next("worker:tests", 0, 20, REQUEST.name))[1]
        [missing] = (await ledger.read_next("orchestrator", 0, 20, MISSING.name))[1]
        assert missing.context["route"] == "test-suite"
        await ledger.execute(
            "orchestrator",
            "lane_start",
            "start",
            {"lane": "incoming", "worker": "new", "branch": "new", "work_items": []},
        )
        assert not (await ledger.read_next("orchestrator", 0, 20, MISSING.name))[1]
        [request] = (await ledger.read_next("worker:new", 0, 20, REQUEST.name))[1]
        assert request.context["lane"] == "incoming"
        await ledger.run(
            "system",
            lambda uow: uow.save_lane(Lane("incoming", "new", (), "new", state="archived")),
        )
        assert not (await ledger.read_next("worker:new", 0, 20, REQUEST.name))[1]
        [missing] = (await ledger.read_next("orchestrator", 0, 20, MISSING.name))[1]
        assert missing.context["route"] == "test-suite"
    finally:
        await ledger.stop()
        await store.close()


async def test_reroute_never_requests_a_release_older_than_proof(project: Path) -> None:
    async with session(project) as e:
        await e.track(replace(PLAN, checks=(TEST,)))
    assert await observe(project, STAGED)
    assert await observe(project, replace(STAGED, release="v10"))
    await report(project, replace(TIMING, release="v10"))
    async with session(project) as e:
        await e.uow.save_route("timing", "other")
        await e.reconcile(route="timing")
        [request] = await e.uow.active_items(REQUEST.name)
        assert request.context["release"] == "v10"
    await report(project, replace(TIMING, lane="other", sequence=2, release="v10"))


async def test_unknown_prior_release_cannot_be_replaced(project: Path) -> None:
    async with session(project) as e:
        await e.track(replace(PLAN, checks=(TEST,)))
    await observe(project, STAGED)
    await observe(project, replace(STAGED, release="v10"))
    await report(project, replace(TIMING, release="v10", passed=False, reason="failure"))
    policy = replace(POLICY, order=("v9", "next"))
    async with session(project, "worker:bench", policy) as e:
        with pytest.raises(LedgerError, match="release"):
            await e.record(replace(TIMING, sequence=2))
    async with session(project, policy=policy) as e:
        assert (await e.status("#17"))["state"] == "gap"


async def test_gap_keeps_missing_owner_visible_across_pages(project: Path) -> None:
    async with session(project) as e:
        for number in range(65):
            await e.track(Requirements(str(number), 1, (LOCAL,)))
        await e.track(replace(PLAN, checks=(LOCAL,)))
    await report(project, replace(UNIT, passed=False, reason="failure"))
    async with session(project) as e:
        [gap] = await e.uow.active_items(GAP.name)
        await e.uow.save_lane(Lane("tests", "tests", (), "tests", state="archived"))
        await e.refresh_recipients()
        assert await e.uow.active_items(GAP.name) == [gap]
        assert not await e.uow.active_items(REQUEST.name)
        assert len(await e.uow.active_items(MISSING.name)) == 66
        await e.uow.save_route("test-suite", "other")
        await e.reconcile(route="test-suite")
        assert not await e.uow.active_items(MISSING.name)
        assert len(await e.uow.active_items(REQUEST.name)) == 65
        assert await e.uow.active_items(GAP.name) == [gap]


async def test_lane_write_skips_unrelated_evidence(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from plotroom.adapters.store_sqlite.evidence_sql import SqliteEvidence
    from plotroom.core.ledger import Ledger

    async with session(project) as e:
        await e.track(PLAN)
        await e.track(Requirements("unrelated", 1, (LOCAL,)))
    await report(project, replace(UNIT, passed=False, reason="failure"))
    reads: list[str] = []
    current = SqliteEvidence.current

    async def traced(store: SqliteEvidence, ref: str) -> Requirements | None:
        reads.append(ref)
        return await current(store, ref)

    monkeypatch.setattr(SqliteEvidence, "current", traced)
    store = SqliteStore("demo", project)
    policy = replace(POLICY, repository="sample/project")
    ledger = Ledger(store, register_evidence(build_catalog(policy.workers), policy), FixedClock())
    ledger.start()
    try:
        await ledger.run(
            "system", lambda uow: uow.save_lane(Lane("fresh", "new", ("#99",), "fresh"))
        )
        assert reads == []
        await ledger.run("system", lambda uow: uow.save_lane(replace(BUILD, work_items=())))
        assert reads == ["#17"]
        [gap] = (await ledger.read_next("orchestrator", 0, 10, GAP.name))[1]
        assert gap.role == "orchestrator"
        reads.clear()
        await ledger.run(
            "system",
            lambda uow: uow.save_lane(Lane("repair", "other", ("sample/project#17",), "repair")),
        )
        assert reads == ["#17"]
        [gap] = (await ledger.read_next("worker:other", 0, 10, GAP.name))[1]
        assert gap.context["lane"] == "repair"
    finally:
        await ledger.stop()
        await store.close()


async def test_gap_lookup_uses_partial_index(project: Path) -> None:
    import sqlite3
    from contextlib import closing

    from plotroom.adapters.store_sqlite.evidence_sql import AFFECTED_GAPS

    store = SqliteStore("demo", project)
    try:
        with closing(sqlite3.connect(store.path)) as db:
            rows = db.execute(
                "EXPLAIN QUERY PLAN " + str(AFFECTED_GAPS),
                {"after": "", "keys": json.dumps(["#17"])},
            )
            plan = [row[-1] for row in rows]
        assert any("SEARCH" in step and "ix_evidence_gap_assignment" in step for step in plan), plan
    finally:
        await store.close()
