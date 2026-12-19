"""Delayed train observations and worker pages across two SQLite restarts."""

import json
from dataclasses import asdict, replace
from functools import partial
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

import test_github_scale
import test_trains
from plotroom.core.catalog import Catalog, build_catalog, register_evidence
from plotroom.core.conflicts import BATCH, REMERGE, WARNING
from plotroom.core.envelope import ok
from plotroom.core.events import Event
from plotroom.core.evidence import REQUEST
from plotroom.core.github_projection import MAIN, GitHubResource
from plotroom.core.lanes import Lane
from plotroom.core.ledger import Ledger
from plotroom.core.merge_controller import MERGE_OBSERVATION_PENDING, MERGE_OBSERVED
from plotroom.core.snapshot import estimate_tokens, render_next, render_snapshot
from plotroom.core.trains import TRAIN_CHANGED, TrainMember, TrainPins
from plotroom.core.unit_of_work import UnitOfWork
from plotroom.ports.conflicts import Result
from test_conflicts import Mirror, items
from test_evidence import LOCAL, POLICY, Source
from test_github_scale import Host, rig
from test_merge_controller_e2e import MAIN as BASE
from test_merge_controller_e2e import NOW, REPO
from test_trains import LIMITS, PASS, QueueDouble, sha

PROJECT = "fixture"
CANDIDATE = sha(1001)
ADVANCED = sha(1002)
WAITING = "worker:author"
TESTS = "worker:tests"
RECIPIENTS = {REMERGE: WAITING, REQUEST.name: TESTS}
PAGE_SIZE = 64  # MCP next_items reads one additional row to detect a continuation.


class CandidateMirror(Mirror):
    def __init__(self, waiting_head: str) -> None:
        super().__init__()
        self.collisions = {waiting_head, CANDIDATE}

    async def compare(self, left: str, right: str) -> Result:
        self.calls.append((left, right))
        return "conflict" if {left, right} == self.collisions else "clean"


def evidence_catalog(_workers: frozenset[str], *, github_repository: str) -> Catalog:
    policy = replace(POLICY, project=PROJECT, repository=github_repository)
    return register_evidence(
        build_catalog(policy.workers, github_repository=github_repository), policy
    )


async def assign(uow: UnitOfWork) -> None:
    await uow.save_lane(Lane("waiting", "author", ("#17",), "pr-3"))
    await uow.save_lane(Lane("tests", "tests", (), "tests"))
    await uow.save_route(LOCAL.route, "tests")


async def observe(uow: UnitOfWork, train: TrainPins, merge_sha: str | None) -> None:
    for member in train.members:
        pull = await uow.pull_request(REPO, member.pr)
        assert pull
        assert pull.head_sha == member.head_sha
        await uow.save_pull_request(replace(pull, state="merged", merge_commit_sha=merge_sha))
    await uow.save_github_resource(
        REPO,
        MAIN,
        "",
        GitHubResource((), attributes={"branch": "main", "head_sha": ADVANCED}, as_of=NOW),
    )


async def check_history(ledger: Ledger, train: TrainPins, *, landed: bool) -> list[Event]:
    detail = await ledger.train_status("clerk", candidate_sha=CANDIDATE)
    assert detail["state"] == ("landed" if landed else "stale")
    assert detail["pins"] == asdict(train)
    # The cold poll alone exceeds the default 100-event page.
    events = await ledger.events_after(0, limit=await ledger.head_seq())
    pending = [e for e in events if e.kind == MERGE_OBSERVATION_PENDING]
    assert sorted(e.fields["number"] for e in pending) == [2, 149]
    landings = [e for e in events if e.kind == TRAIN_CHANGED and e.fields["state"] == "landed"]
    assert [e.fields["candidate_sha"] for e in landings] == ([CANDIDATE] if landed else [])
    observed = [e for e in events if e.kind == MERGE_OBSERVED]
    expected = [(m.pr, m.head_sha, CANDIDATE, "gated") for m in train.members] if landed else []
    actual = [
        (
            e.fields["number"],
            e.fields["head_sha"],
            e.fields["merge_sha"],
            e.fields["classification"],
        )
        for e in observed
    ]
    assert sorted(actual) == expected
    return pending + landings + observed


def check_budget(data: dict[str, Any], budget: int) -> None:
    assert estimate_tokens(json.dumps(ok(data), ensure_ascii=False, indent=2)) <= budget


async def check_pages(ledger: Ledger, role: str, budget: int, ids: dict[str, str]) -> None:
    board, github, triggers, claims, freeze, error = await ledger.snapshot_observation(role)
    cursor, entries, lanes, details = board
    offset = 0
    while True:
        snapshot = render_snapshot(
            PROJECT,
            cursor,
            entries,
            lanes,
            budget,
            lane_details=details,
            lane_offset=offset,
            github=github,
            github_error=error,
            claim_count=claims,
            trigger_counts=triggers,
            freeze_reason=freeze,
        )
        check_budget(snapshot, budget)
        assert snapshot["open_prs"] == 148
        for kind, recipient in RECIPIENTS.items():
            assert snapshot["open_items"].get(kind, 0) == int(recipient == role)
            shown = [row["id"] for row in snapshot["items"] if row["kind"] == kind]
            if budget == 2000 or shown:
                assert shown == ([ids[kind]] if recipient == role else [])
        if "next_lane_offset" not in snapshot:
            break
        assert offset < snapshot["next_lane_offset"] < len(details)
        offset = snapshot["next_lane_offset"]

    for kind, recipient in RECIPIENTS.items():
        expected = [ids[kind]] if role == recipient else []
        seen: list[str] = []
        offset = 0
        while True:
            cursor, rows = await ledger.read_next(role, offset, PAGE_SIZE + 1, kind)
            page = render_next(
                cursor, rows[:PAGE_SIZE], offset, budget, has_more=len(rows) > PAGE_SIZE
            )
            check_budget(page, budget)
            for row in page["items"]:
                assert row["kind"] == kind
                seen.append(row["id"])  # Also present when details_omitted is true.
            if "next_offset" not in page:
                break
            assert offset < page["next_offset"] == len(seen) <= len(entries)
            offset = page["next_offset"]
        assert seen == expected


async def test_delayed_train_and_worker_pages_survive_reconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = Host(150)
    train = TrainPins(
        BASE, CANDIDATE, tuple(TrainMember(n, host.repo.pulls[n].head) for n in (2, 149))
    )
    mirror = CandidateMirror(host.repo.pulls[3].head)
    queue = QueueDouble(train)
    land = Mock(wraps=queue.land)
    monkeypatch.setattr(queue, "land", land)
    monkeypatch.setattr(test_github_scale, "build_catalog", evidence_catalog)
    monkeypatch.setattr(test_github_scale, "Ledger", partial(Ledger, conflict_checker=mirror))
    monkeypatch.setattr(test_trains, "REPO", REPO)

    async with rig(tmp_path, host, train_limits=LIMITS) as poll:
        ledger = poll.ledger
        await ledger.initialize_overlaps()
        await poll.cycle()
        assert host.individual == set(range(1, 151))
        await ledger.run("system", assign)
        ledger.evidence_source = Source()
        await ledger.execute("orchestrator", "evidence_sync", "sync", {"work_item": "#17"})
        [request] = await items(ledger, REQUEST.name, TESTS)
        assert request.role == TESTS
        assert request.context["work_item"] == "#17"
        assert request.context["route"] == LOCAL.route
        assert request.context["environment"] == "local"
        await ledger.train_submit("clerk", train)
        await ledger.train_result("clerk", train, PASS)
        # Tip and candidate comparisons precede the quadratic PR-pair scan.
        for _ in range(2 * len(host.repo.pulls) // BATCH + 1):
            await ledger.refresh_conflicts()
            if warnings := await items(ledger, WARNING, WAITING):
                break
        else:
            pytest.fail("missing train conflict for the waiting lane")
        [warning] = warnings
        assert warning.context["lane"] == "waiting"
        [comparison] = warning.context["comparisons"]
        assert (comparison["pr"], comparison["candidate"], comparison["members"]) == (
            3,
            CANDIDATE,
            [2, 149],
        )
        assert not await items(ledger, REMERGE, WAITING)
        host.individual.clear()
        assert (await ledger.train_gate("clerk", train, fixture=queue)).verdict == "MERGE"
        assert host.individual == {2, 149}
        assert queue.writes == [train]
        await ledger.run("system", lambda uow: observe(uow, train, None))
        await ledger.refresh_conflicts()
        assert not await items(ledger, REMERGE, WAITING)
        await check_history(ledger, train, landed=False)
        assert (await ledger.train_gate("clerk", train, fixture=queue)).verdict == "REFUSE"
        land.assert_called_once_with(REPO, train)
        assert queue.writes == [train]

    first_history: list[Event] | None = None
    ids = {REQUEST.name: request.id}
    for _ in range(2):
        async with rig(tmp_path, host, train_limits=LIMITS) as poll:
            ledger = poll.ledger
            await ledger.initialize_overlaps()
            if first_history is None:
                await check_history(ledger, train, landed=False)
                assert not await items(ledger, REMERGE, WAITING)
            else:
                assert await check_history(ledger, train, landed=True) == first_history
                for kind, role in RECIPIENTS.items():
                    [saved] = await items(ledger, kind, role)
                    assert saved.id == ids[kind]
            await ledger.run("system", lambda uow: observe(uow, train, CANDIDATE))
            if first_history is None:
                await ledger.refresh_conflicts()
                assert not await items(ledger, REMERGE, WAITING)
                mirror.landed.add((CANDIDATE, ADVANCED))
            await ledger.refresh_conflicts()
            assert (await ledger.train_gate("clerk", train, fixture=queue)).verdict == "REFUSE"
            land.assert_called_once_with(REPO, train)
            history = await check_history(ledger, train, landed=True)
            assert queue.writes == [train]
            [prompt] = await items(ledger, REMERGE, WAITING)
            assert prompt.role == WAITING
            assert prompt.id != request.id
            assert (prompt.context["pr"], prompt.context["merge_sha"], prompt.context["tip"]) == (
                3,
                CANDIDATE,
                ADVANCED,
            )
            if first_history is None:
                first_history = history
                ids[REMERGE] = prompt.id
            assert history == first_history
            for role in (WAITING, TESTS):
                for budget in (256, 2000):
                    await check_pages(ledger, role, budget, ids)
