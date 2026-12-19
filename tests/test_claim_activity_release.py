"""Proposal and assignment decisions inside the existing project writer."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import replace

import pytest

from fakes import START, MemoryStore
from plotroom.core.catalog import build_catalog
from plotroom.core.claim_activity import BranchObservation
from plotroom.core.claim_release import (
    RELEASE_PROPOSAL,
    ClaimEvidence,
    ClaimPolicy,
    confirm_release,
    reconcile_proposals,
)
from plotroom.core.claims import Claim
from plotroom.core.events import LedgerError, format_time
from plotroom.core.github import PullRequest
from plotroom.core.lanes import LANE_WAITING
from plotroom.core.ledger import Ledger
from plotroom.core.next_items import Item
from plotroom.core.unit_of_work import UnitOfWork
from test_claim_activity import FIRST, FRESH, LANE, REPO, SECOND, SHA, WINDOW, Window, heartbeat

POLICY = ClaimPolicy(REPO, WINDOW, FRESH)
OWNER = "worker:alice"
BUILD = replace(LANE, work_items=(*LANE.work_items, "ORG/demo#01"))
PATHS = ("src/a", "tests/a", "src/b")


@pytest.fixture
def window() -> Window:
    w = Window()
    w.poll(30)
    w.poll(30)
    return w


@pytest.fixture
async def writer(window: Window) -> AsyncIterator[Ledger]:
    catalog = build_catalog(frozenset({"alice", "bob", "carol"}), github_repository=REPO)
    catalog.register_item(RELEASE_PROPOSAL)
    ledger = Ledger(MemoryStore(), catalog, window.clock, github_repository=REPO)
    ledger.start()

    async def seed(uow: UnitOfWork) -> None:
        await uow.save_lane(BUILD)
        await uow.save_claims([Claim(BUILD.id, path, "work") for path in PATHS])
        await uow.raise_item(LANE_WAITING, "sibling", "orchestrator", {"lane": "sibling"})

    try:
        await ledger.run("system", seed)
        yield ledger
    finally:
        await ledger.stop()


def evidence(w: Window) -> ClaimEvidence:
    return ClaimEvidence(
        links={BUILD.id: {"src/a": (FIRST,), "tests/a": (FIRST,), "src/b": (SECOND,)}},
        items={BUILD.id: w.work},
        branches=w.remote,
    )


async def tick(ledger: Ledger, state: ClaimEvidence) -> list[Item]:
    await ledger.run("system", lambda uow: reconcile_proposals(uow, POLICY, state))
    board = (await ledger.read_board("orchestrator"))[1]
    assert any(item.kind == LANE_WAITING and item.subject_ref == "sibling" for item in board)
    return [item for item in board if item.kind == RELEASE_PROPOSAL.name]


@pytest.mark.parametrize("role", [OWNER, "orchestrator"])
async def test_proposal_is_stable_until_explicit_confirmation(
    writer: Ledger, window: Window, role: str
) -> None:
    state = evidence(window)
    first, second = await tick(writer, state)
    assert first.context["work_items"] == ["#1"]
    assert first.context["globs"] == ["src/a", "tests/a"]
    window.poll(10)
    assert await tick(writer, state) == [first, second]
    assert (await writer.read_board(OWNER))[3] == [BUILD]
    assert len((await writer.read_claims(OWNER, None, 0, 10))[1]) == 3
    fresh = BranchObservation(REPO, FIRST.branch, window.clock.now(), SHA, ())

    async def release(uow: UnitOfWork) -> dict[str, object]:
        return await confirm_release(uow, POLICY, state, BUILD.id, first.id, {FIRST.branch: fresh})

    for caller in ("clerk", "worker:bob"):
        with pytest.raises(LedgerError, match="owner"):
            await writer.run(caller, release)
    audit = await writer.run(role, release)
    assert audit["actor"] == role
    assert audit["released_at"] == format_time(window.clock.now())
    assert audit["lane"] == BUILD.id
    assert audit["work_items"] == ["#1"]
    assert audit["globs"] == ["src/a", "tests/a"]
    assert audit["quiet_since"] == format_time(START)
    assert audit["window_seconds"] == 60
    assert audit["worker_evidence"] == {
        "#1": {"heartbeat_at": None, "message_at": None, "unpushed": False}
    }
    assert audit["branch_evidence"] == {
        FIRST.branch: {"head_sha": SHA, "open_pulls": [], "as_of": format_time(window.clock.now())}
    }
    assert (await writer.read_board(OWNER))[3] == [replace(BUILD, work_items=("#2", "1"))]
    assert (await writer.read_claims(OWNER, None, 0, 10))[1] == [Claim(BUILD.id, "src/b", "work")]
    with pytest.raises(LedgerError, match="proposal"):
        await writer.run(role, release)
    assert await tick(writer, state) == [second]


@pytest.mark.parametrize("change", ["heartbeat", "unpushed", "unverified", "moved", "pull", "path"])
async def test_recheck_before_release_holds_all_paths(
    writer: Ledger, window: Window, change: str
) -> None:
    state = evidence(window)
    first, _ = await tick(writer, state)
    window.poll(1)
    fresh = BranchObservation(REPO, FIRST.branch, window.clock.now(), SHA, ())
    if change in ("heartbeat", "unpushed"):
        event = heartbeat(window.clock, 1, unpushed=change == "unpushed")
        window.work["#1"] = window.work["#1"].reported(event)
    elif change == "moved":
        fresh = replace(fresh, head_sha="b" * 40)
    elif change == "pull":
        fresh = replace(fresh, open_pulls=(2,))
    elif change == "path":
        state.links[BUILD.id]["tests/a"] = (SECOND,)
    reads = {} if change == "unverified" else {FIRST.branch: fresh}
    with pytest.raises(LedgerError, match="proposal"):
        await writer.run(
            OWNER, lambda uow: confirm_release(uow, POLICY, state, BUILD.id, first.id, reads)
        )
    assert (await writer.read_board(OWNER))[3] == [BUILD]
    assert len((await writer.read_claims(OWNER, None, 0, 10))[1]) == 3


async def test_shared_paths_never_split_a_release_and_old_consent_cannot_be_reused(
    writer: Ledger, window: Window
) -> None:
    state = evidence(window)
    state.links[BUILD.id]["tests/a"] = (FIRST, SECOND)
    [proposal] = await tick(writer, state)
    assert proposal.context["work_items"] == ["#1", "#2"]
    assert proposal.context["globs"] == sorted(PATHS)
    window.work["#1"] = window.work["#1"].reported(heartbeat(window.clock, 1))
    assert await tick(writer, state) == []
    window.poll(30)
    window.poll(30)
    [again] = await tick(writer, state)
    assert again.id != proposal.id
    del state.links[BUILD.id]["tests/a"]
    assert await tick(writer, state) == []


def test_finished_checklist_releases_only_items_without_claims_or_vetoes(window: Window) -> None:
    state = evidence(window)
    assert state.held(BUILD, REPO, PATHS, finished=False) == {"#1", "#2", "1"}
    assert state.held(BUILD, REPO, PATHS, finished=True) == {"#1", "#2"}
    assert state.held(BUILD, REPO, ["legacy"], finished=True) == {"#1", "#2", "1"}
    assert state.held(BUILD, REPO, [], finished=True) == set()
    window.work["#1"] = window.work["#1"].reported(heartbeat(window.clock, 1, unpushed=True))
    assert state.held(BUILD, REPO, [], finished=True) == {"#1"}
    for globs in (["src/a"], ["legacy"], None):
        with pytest.raises(LedgerError, match="unpushed"):
            state.guard_release(BUILD.id, globs)
    state.guard_release(BUILD.id, ["src/b"])


@pytest.mark.parametrize("source", [REPO.upper(), None, "elsewhere/demo"])
async def test_concurrent_open_pull_in_projection_protects_matching_branch(
    writer: Ledger, window: Window, source: str | None
) -> None:
    state = evidence(window)
    first, second = await tick(writer, state)
    now = format_time(window.clock.now())
    pull = PullRequest(REPO, 8, FIRST.branch, SHA, source, "open", now, now, True, 1)
    await writer.run("system", lambda uow: uow.save_pull_request(pull))
    expected = [first, second] if source == "elsewhere/demo" else [second]
    assert await tick(writer, state) == expected


async def test_competing_confirmations_and_alias_starts_have_one_winner(
    writer: Ledger, window: Window
) -> None:
    state = evidence(window)
    first, _ = await tick(writer, state)
    read = BranchObservation(REPO, FIRST.branch, window.clock.now(), SHA, ())

    async def confirm(uow: UnitOfWork) -> None:
        await confirm_release(uow, POLICY, state, BUILD.id, first.id, {FIRST.branch: read})

    async def start(worker: str, ref: str) -> None:
        await writer.execute(
            "orchestrator",
            "lane_start",
            worker,
            {"lane": worker, "branch": worker, "worker": worker, "work_items": [ref]},
        )

    def one_refusal(results: Sequence[BaseException | None], reason: str) -> None:
        assert results.count(None) == 1
        [error] = [result for result in results if result is not None]
        assert isinstance(error, LedgerError)
        assert error.code == "conflict"
        assert reason in error.message

    confirmations = await asyncio.gather(
        writer.run(OWNER, confirm), writer.run("orchestrator", confirm), return_exceptions=True
    )
    one_refusal(confirmations, "proposal")
    starts = await asyncio.gather(
        start("bob", "#1"), start("carol", "ORG/demo#01"), return_exceptions=True
    )
    one_refusal(starts, "already assigned")
