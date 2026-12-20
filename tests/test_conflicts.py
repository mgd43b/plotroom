"""Textual advice against local object histories and a projected project."""

import asyncio
import os
import subprocess
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import pytest

from conftest import authenticated_client
from fakes import FixedClock
from plotroom.adapters.git_conflicts import GitConflicts
from plotroom.adapters.github import GITHUB_API
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.app.config import GitHubConfig, load_config
from plotroom.app.runtime import ProjectRuntime
from plotroom.app.serve import Daemon
from plotroom.core import unit_of_work
from plotroom.core.catalog import build_catalog
from plotroom.core.conflicts import BATCH, PAGE, ConflictMonitor
from plotroom.core.events import LedgerError
from plotroom.core.github import PULL_REQUESTS, ObservedPull, apply_pull_poll
from plotroom.core.github_projection import MAIN, GitHubResource
from plotroom.core.lane_binding import SessionCheckout
from plotroom.core.ledger import Ledger
from plotroom.core.next_items import Item
from plotroom.core.unit_of_work import UnitOfWork
from plotroom.ports.conflicts import Candidate, ConflictChecker, Result
from test_claims_e2e import REPO as PATH_REPO
from test_claims_e2e import WORKERS, Repository, call, claim
from test_claims_e2e import repository as repository
from test_claims_e2e import start as start_worker
from test_daemon import bearer, make_config, run_daemon, stop

REPO = "fixture/project"
STAMP = "2026-12-19T12:00:00Z"
TIP = "a" * 40
QUEUE = "d" * 40
LANDING = "e" * 40


def sha(number: int) -> str:
    return f"{number:040x}"


class Mirror:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.landed: set[tuple[str, str]] = set()
        self.collisions: set[str] = {sha(1)}
        self.started = asyncio.Event()
        self.resume = asyncio.Event()
        self.resume.set()
        self.concurrent = self.peak = 0

    async def compare(self, left: str, right: str) -> Result:
        self.calls.append((left, right))
        self.concurrent += 1
        self.peak = max(self.peak, self.concurrent)
        self.started.set()
        await self.resume.wait()
        await asyncio.sleep(0)
        self.concurrent -= 1
        return "conflict" if {left, right} & self.collisions else "clean"

    async def is_ancestor(self, ancestor: str, tip: str) -> bool:
        return (ancestor, tip) in self.landed


@asynccontextmanager
async def project(root: Path, mirror: ConflictChecker | None = None) -> AsyncGenerator[Ledger]:
    store = SqliteStore("demo", root)
    await store.migrate()
    ledger = Ledger(
        store,
        build_catalog(frozenset({"dev"}), github_repository=REPO),
        FixedClock(),
        github_repository=REPO,
        conflict_checker=mirror,
    )
    ledger.start()
    try:
        await ledger.initialize_overlaps()
        yield ledger
    finally:
        await ledger.stop()
        await store.close()


def pr(
    n: int, *, head: str = "", merged: bool = False, closed: bool = False, merge: str | None = None
) -> ObservedPull:
    return ObservedPull(
        n,
        f"topic-{n}",
        head or sha(n),
        REPO,
        "merged" if merged else "closed" if closed else "open",
        STAMP,
        "",
        merge_commit_sha=merge,
    )


async def poll(ledger: Ledger, *pulls: ObservedPull) -> None:
    cursor = await ledger.fetch_cursor(REPO, PULL_REQUESTS)
    assert await ledger.run("system", lambda u: apply_pull_poll(u, REPO, cursor, pulls, STAMP))


async def main(ledger: Ledger, tip: str = TIP, *, complete: bool = True) -> None:
    resource = GitHubResource((), complete, {"branch": "trunk", "head_sha": tip})
    await ledger.run("system", lambda u: u.save_github_resource(REPO, MAIN, "", resource))


async def start(ledger: Ledger, n: int) -> dict[str, Any]:
    return (
        await ledger.execute(
            "orchestrator",
            "lane_start",
            f"start-{n}",
            {"lane": f"lane-{n}", "worker": "dev", "branch": f"topic-{n}", "work_items": []},
        )
    ).result


async def items(ledger: Ledger, kind: str, role: str = "orchestrator") -> list[Item]:
    return (await ledger.read_next(role, 0, 500, kind))[1]


async def details(ledger: Ledger, n: int, offset: int = 0) -> list[dict[str, Any]]:
    verdict = await ledger.merge_gate("clerk", n, conflict_offset=offset)
    return asdict(verdict)["textual_conflicts"]["comparisons"]


async def test_git_same_file_clean_conflict_changed_default_and_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "mirror"
    repo.mkdir()

    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", *args],
            cwd=repo,
            text=True,
            env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"},
        ).strip()

    git("init", "-q", "-b", "trunk")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.org")

    def commit(first: str, last: str) -> str:
        (repo / "file").write_text(first + "\n1\n2\n3\n4\n5\n" + last + "\n")
        git("add", ".")
        git("commit", "-qm", "fixture")
        return git("rev-parse", "HEAD")

    (repo / ".gitattributes").write_text("file merge=custom\n")
    base = commit("first", "last")
    git("switch", "-qc", "left")
    left = commit("left", "last")
    git("switch", "-qc", "right", base)
    right = commit("first", "right")
    git("switch", "-q", "trunk")
    tip = commit("changed", "last")
    sentinel = tmp_path / "driver"
    driver = f"touch '{sentinel}'"
    git("config", "merge.custom.driver", driver)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "merge.custom.driver")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", driver)
    objects = repo / ".git" / "objects"
    before = (git("show-ref"), set(objects.rglob("*")))
    mirror = GitConflicts(repo / ".git")
    assert await mirror.compare(left, right) == "clean"
    blob = git("rev-parse", f"{left}:file")
    loose = objects / blob[:2] / blob[2:]
    assert await mirror.compare(base, left) == "clean"
    moved = loose.rename(tmp_path / "missing-blob")
    try:
        assert await mirror.compare(base, left) == "unknown"
    finally:
        moved.rename(loose)
    assert await mirror.compare(left, tip) == "conflict"
    assert await mirror.compare(left, "trunk") == "unknown"
    assert await mirror.compare(left, sha(88)) == "unknown"
    assert await GitConflicts(repo / ".git", timeout=0).compare(left, right) == "unknown"
    assert await mirror.is_ancestor(base, left)
    assert not await mirror.is_ancestor(tip, left)
    assert not sentinel.exists()
    assert before == (git("show-ref"), set(objects.rglob("*")))


async def test_queue_only_stale_answers_and_removal(tmp_path: Path) -> None:
    mirror = Mirror()
    mirror.collisions = {QUEUE}
    async with project(tmp_path, mirror) as ledger:
        await main(ledger)
        await poll(ledger, pr(1), pr(2), pr(3))
        await ledger.refresh_conflicts()
        assert len(mirror.calls) == 6
        assert not await items(ledger, "textual_conflict")
        ordered = ((2, sha(2)), (1, sha(1)))
        candidate = Candidate(QUEUE, TIP, ordered)
        await ledger.set_conflict_candidate(candidate)
        mirror.started.clear()
        mirror.resume.clear()
        pending = asyncio.create_task(ledger.refresh_conflicts())
        await asyncio.wait_for(mirror.started.wait(), 2)
        await ledger.set_conflict_candidate(Candidate(sha(99), TIP, ordered))
        mirror.resume.set()
        await pending
        assert not await items(ledger, "textual_conflict")
        await ledger.set_conflict_candidate(candidate)
        await ledger.refresh_conflicts()
        [row] = [r for r in await details(ledger, 3) if r["result"] == "conflict"]
        assert row["candidate"] == QUEUE
        assert row["members"] == [2, 1]
        assert len(mirror.calls) == 8
        await ledger.set_conflict_candidate(None)
        assert not await items(ledger, "textual_conflict")
        assert all("candidate" not in row for row in await details(ledger, 3))
        await ledger.set_conflict_candidate(candidate)
        mirror.started.clear()
        mirror.resume.clear()
        pending = asyncio.create_task(ledger.refresh_conflicts())
        await asyncio.wait_for(mirror.started.wait(), 2)
        await main(ledger, sha(100))
        mirror.resume.set()
        await pending
        assert not await items(ledger, "textual_conflict")
        assert all("candidate" not in row for row in await details(ledger, 3))


async def test_late_conflict_cannot_replace_newer_clean_result(tmp_path: Path) -> None:
    slow = Mirror()
    slow.resume.clear()
    store = SqliteStore("demo", tmp_path)
    try:
        async with project(tmp_path, Mirror()) as ledger:
            await main(ledger)
            await poll(ledger, pr(1), pr(2))
            old = ConflictMonitor(REPO, slow, store)
            pending = asyncio.create_task(old.refresh(ledger))
            try:
                await asyncio.wait_for(slow.started.wait(), 2)
                await poll(ledger, pr(1, head=sha(77)))
                await ledger.refresh_conflicts()
                fresh = await details(ledger, 1)
                assert [row["result"] for row in fresh] == ["clean", "clean"]
            finally:
                slow.resume.set()
                await pending
            assert await details(ledger, 1) == fresh
            assert not await items(ledger, "textual_conflict")
    finally:
        await store.close()


async def test_exact_cache_moves_bounded_work_and_pages(tmp_path: Path) -> None:
    mirror = Mirror()
    async with project(tmp_path, mirror) as ledger:
        await main(ledger)
        await poll(ledger, pr(1), pr(2), pr(3))
        assert {r["result"] for r in await details(ledger, 1)} == {"unknown"}
        await ledger.refresh_conflicts()
        assert len(set(mirror.calls)) == 6
        await ledger.refresh_conflicts()
        assert len(mirror.calls) == 6
        await poll(ledger, pr(2, head=sha(77)))
        await ledger.refresh_conflicts()
        assert len(mirror.calls) == 9
        await main(ledger, sha(80))
        await ledger.refresh_conflicts()
        assert len(mirror.calls) == 12
        await main(ledger, complete=False)
        assert any(r["result"] == "unknown" for r in await details(ledger, 1))
        await main(ledger, sha(80))
        await ledger.refresh_conflicts()
    async with project(tmp_path, mirror) as ledger:
        mirror.calls.clear()
        await ledger.refresh_conflicts()
        assert not mirror.calls
        await poll(ledger, *(pr(i) for i in range(4, 151)))
        await ledger.refresh_conflicts()
        assert 0 < len(mirror.calls) <= BATCH
        assert mirror.peak <= 4
        await ledger.refresh_conflicts()
        assert BATCH < len(mirror.calls) <= BATCH * 2
        assert len(set(mirror.calls)) == len(mirror.calls)
        assert len(await details(ledger, 1)) == PAGE
        assert len(await details(ledger, 1, PAGE)) == PAGE
        assert len(await items(ledger, "textual_conflict")) <= 1


async def test_before_and_after_lane_assignment_replay_gate_and_default_off(tmp_path: Path) -> None:
    config = tmp_path / "fixture.toml"
    config.write_text('[projects.demo.github]\nrepository = "fixture/project"\n')
    assert load_config(config, {}).github["demo"].conflict_mirror is None
    config.write_text(config.read_text() + 'conflict_mirror = "mirror.git"\n')
    assert load_config(config, {}).github["demo"].conflict_mirror == tmp_path / "mirror.git"
    async with project(tmp_path) as ledger:
        await main(ledger)
        await poll(ledger, pr(1), pr(2))
        before = asdict(await ledger.merge_gate("clerk", 1))
        assert "textual_conflicts" not in before
        assert not await ledger.refresh_conflicts()
        assert "textual_conflicts" not in await start(ledger, 3)
    async with project(tmp_path, Mirror()) as ledger:
        await ledger.refresh_conflicts()
        after = asdict(await ledger.merge_gate("clerk", 1))
        assert after.pop("textual_conflicts")
        assert after == before
        result = await start(ledger, 2)
        assert result["textual_conflicts"][0]["prs"] == [1, 2]
        await poll(ledger, pr(3))
        await ledger.refresh_conflicts()
        assert {
            row.context["lane"] for row in await items(ledger, "textual_conflict", "worker:dev")
        } == {"lane-2", "lane-3"}
        with pytest.raises(LedgerError, match="clerk"):
            await ledger.merge_gate("worker:dev", 1)
        await poll(ledger, pr(1, closed=True))
        assert not await items(ledger, "textual_conflict")
        # The assignment is immutable. Replaying it must not revive a closed peer.
        assert await start(ledger, 2) == {
            k: v for k, v in result.items() if k != "textual_conflicts"
        }
        await ledger.refresh_conflicts()
        assert not await items(ledger, "remerge_now")
    async with project(tmp_path) as ledger:
        assert "textual_conflicts" not in await start(ledger, 2)


async def test_delayed_landing_only_on_updated_default_two_waiters_restart_ack(
    tmp_path: Path,
) -> None:
    mirror = Mirror()
    async with project(tmp_path, mirror) as ledger:
        await main(ledger)
        await start(ledger, 2)
        await start(ledger, 3)
        await poll(ledger, pr(1), pr(2), pr(3))
        await ledger.refresh_conflicts()
        await poll(ledger, pr(1, merged=True))
        await poll(ledger, pr(2, head=sha(88)))  # Another push before merge SHA enrichment.
        await ledger.refresh_conflicts()
        assert not await items(ledger, "remerge_now")
    async with project(tmp_path, mirror) as ledger:
        await poll(ledger, pr(1, merged=True, merge=LANDING))
        await ledger.refresh_conflicts()
        assert not await items(ledger, "remerge_now")
        mirror.landed.add((LANDING, sha(100)))
        await main(ledger, sha(100))
        await ledger.refresh_conflicts()
        notices = await items(ledger, "remerge_now", "worker:dev")
        assert sorted(item.context["pr"] for item in notices) == [2, 3]
        for item in notices:
            assert item.context["branch"] == "trunk"
            assert item.context["tip"] == sha(100)
            assert item.context["merge_sha"] == LANDING
            assert item.context["landed_pr"] == 1
            await ledger.execute(
                "worker:dev",
                "ack",
                item.id,
                {"item": item.id},
                checkout=SessionCheckout("worktree", branch=f"topic-{item.context['pr']}"),
            )
    async with project(tmp_path, mirror) as ledger:
        await poll(ledger, pr(1, merged=True, merge=LANDING))
        await ledger.refresh_conflicts()
        assert not await items(ledger, "remerge_now")


@pytest.mark.parametrize("enabled", [False, True])
async def test_supervised_fixture_preserves_path_items_and_gate(
    tmp_path: Path, repository: Repository, monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    token = tmp_path / "credential"
    token.write_text("fixture")
    config = replace(
        make_config(tmp_path),
        workers={"demo": WORKERS},
        github={
            "demo": GitHubConfig(
                PATH_REPO,
                token,
                GITHUB_API,
                60,
                conflict_mirror=tmp_path / "mirror.git" if enabled else None,
            )
        },
    )
    runtimes: list[ProjectRuntime] = []
    original = ProjectRuntime.start

    def capture(runtime: ProjectRuntime) -> None:
        runtimes.append(runtime)
        original(runtime)

    mirror = Mirror()
    mirror.collisions = {sha(101)}

    def checker(path: Path) -> Mirror:
        assert enabled
        assert path == tmp_path / "mirror.git"
        return mirror

    monkeypatch.setattr(ProjectRuntime, "start", capture)
    monkeypatch.setattr("plotroom.app.serve.GitConflicts", checker)
    daemon = Daemon(config, clock=FixedClock())
    access = bearer(config)
    task, port = await run_daemon(daemon)
    try:
        ledger = daemon.ledgers["demo"]
        assert (ledger.follow_conflicts in runtimes[0].inputs) == enabled
        async with authenticated_client(f"http://127.0.0.1:{port}/mcp", access) as orch:
            await start_worker(orch, "alice")
            await start_worker(orch, "bob")
            await claim(orch, "bob", "src/**")
            repository.pull(1, "alice", "src/one.py")
            repository.pull(2, "bob", "src/one.py")
            await repository.refresh()
            await ledger.refresh_conflicts()
            [overlap] = (await call(orch, "next", kind="pr_claim_overlap"))["items"]
            assert overlap["context"]["prs"] == [1]
            assert overlap["context"]["matches"][0]["paths"] == ["src/one.py"]
            gate = await call(orch, "merge_gate", pr=2)
            assert ("textual_conflicts" in gate) == enabled
            warnings = (await call(orch, "next", kind="textual_conflict"))["items"]
            if enabled:
                assert gate["textual_conflicts"]["comparisons"][0]["prs"] == [1, 2]
                assert {w["context"]["lane"] for w in warnings} == {"alice", "bob"}
            else:
                assert not warnings
                assert not mirror.calls
                assert not (await call(orch, "next", kind="remerge_now"))["items"]
    finally:
        await stop(daemon, task)


@pytest.mark.parametrize(
    "sequence", ["tip-first", "members-first", "withdrawn", "replaced", "other-sha"]
)
async def test_queued_landing_requires_an_exact_member_merge(tmp_path: Path, sequence: str) -> None:
    mirror = Mirror()
    mirror.collisions = {QUEUE}
    mirror.landed = {(QUEUE, sha(100)), (LANDING, sha(100))}
    members = ((2, sha(2)), (1, sha(1)))
    async with project(tmp_path, mirror) as ledger:
        await main(ledger)
        await start(ledger, 3)
        await poll(ledger, pr(1), pr(2), pr(3))
        await ledger.set_conflict_candidate(Candidate(QUEUE, TIP, members))
        await ledger.refresh_conflicts()
        assert await items(ledger, "textual_conflict")
        if sequence == "withdrawn":
            await ledger.set_conflict_candidate(None)
        if sequence == "replaced":
            await ledger.set_conflict_candidate(Candidate(sha(99), TIP, members))
        if sequence == "members-first":
            await poll(ledger, pr(1, merged=True), pr(2, merged=True))
        await main(ledger, sha(100))
        await ledger.refresh_conflicts()
        assert not await items(ledger, "remerge_now")
    async with project(tmp_path, mirror) as ledger:
        commit = LANDING if sequence == "other-sha" else QUEUE
        await poll(ledger, pr(1, merged=True, merge=commit), pr(2, merged=True, merge=commit))
        await ledger.refresh_conflicts()
        notices = await items(ledger, "remerge_now")
        if sequence in {"tip-first", "members-first"}:
            [prompt] = notices
            assert prompt.context["merge_sha"] == QUEUE
            assert prompt.context["pr"] == 3
            await ledger.execute("orchestrator", "ack", "seen", {"item": prompt.id})
            await ledger.refresh_conflicts()
            assert not await items(ledger, "remerge_now")
        else:
            assert not notices


async def test_shared_landing_and_force_push_revalidate_one_item(tmp_path: Path) -> None:
    mirror = Mirror()
    mirror.collisions = {sha(3)}
    mirror.landed = {(LANDING, TIP)}
    async with project(tmp_path, mirror) as ledger:
        await main(ledger)
        await start(ledger, 3)
        await poll(ledger, pr(1), pr(2), pr(3))
        await ledger.refresh_conflicts()
        await poll(ledger, pr(1, merged=True, merge=LANDING), pr(2, merged=True, merge=LANDING))
        await ledger.refresh_conflicts()
        [original] = await items(ledger, "remerge_now")
        await main(ledger, sha(100))
        assert not await items(ledger, "remerge_now")
        await ledger.refresh_conflicts()
        assert not await items(ledger, "remerge_now")
    async with project(tmp_path, mirror) as ledger:
        mirror.landed.add((LANDING, sha(101)))
        await main(ledger, sha(101))
        await ledger.refresh_conflicts()
        [current] = await items(ledger, "remerge_now")
        assert current.id == original.id
        assert current.context["tip"] == sha(101)
        await ledger.execute("orchestrator", "ack", "read", {"item": original.id})
        await main(ledger)
        await ledger.refresh_conflicts()
        assert not await items(ledger, "remerge_now")


async def test_summary_wakes_for_a_new_pair_beyond_the_preview(tmp_path: Path) -> None:
    class DisjointPairs(Mirror):
        async def compare(self, left: str, right: str) -> Result:
            number = int(left, 16)
            return "conflict" if number % 2 and right == sha(number + 1) else "clean"

    async with project(tmp_path, DisjointPairs()) as ledger:
        await main(ledger)
        await poll(ledger, *(pr(n) for n in range(1, 21)))
        while await ledger.refresh_conflicts():
            pass
        [first] = await items(ledger, "textual_conflict")
        assert len(first.context["comparisons"]) == PAGE
        await ledger.execute("orchestrator", "ack", "quiet", {"item": first.id})
        await poll(ledger, pr(21), pr(22))
        while await ledger.refresh_conflicts():
            pass
        [updated] = await items(ledger, "textual_conflict")
        assert updated.id == first.id
        assert updated.context["comparisons"] == first.context["comparisons"]
        assert updated.context["prs"] == list(range(1, 23))
        assert updated.context["total"] == 11
        assert (await details(ledger, 21))[0]["prs"] == [21, 22]


async def test_metadata_refresh_does_not_reconcile_pairs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0
    original = unit_of_work.reconcile

    async def counted(uow: UnitOfWork, repo: str) -> None:
        nonlocal calls
        calls += 1
        await original(uow, repo)

    async with project(tmp_path, Mirror()) as ledger:
        await main(ledger)
        await poll(ledger, pr(1), pr(2))
        await start(ledger, 2)
        await ledger.refresh_conflicts()
        monkeypatch.setattr(unit_of_work, "reconcile", counted)

        async def refresh(uow: UnitOfWork) -> None:
            current = await uow.pull_request(REPO, 2)
            lane = await uow.find_lane("lane-2")
            tip = await uow.github_resource(REPO, MAIN)
            assert current
            assert lane
            assert tip
            await uow.save_pull_request(replace(current, title="Edited"))
            await uow.save_pull_request(
                replace(current, number=99, state="closed"), historical=True
            )
            await uow.save_github_resource(REPO, MAIN, "", replace(tip, generation=2))
            await uow.save_lane(replace(lane, waiting_on="review"))

        await ledger.run("system", refresh)
        assert calls == 0
        assert await items(ledger, "textual_conflict", "worker:dev")
        await poll(ledger, pr(2, head=sha(44)))
        assert calls == 1
        assert not await items(ledger, "textual_conflict", "worker:dev")
