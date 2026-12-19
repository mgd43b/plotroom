"""Scale summaries must leave room for work that does not follow PR list changes."""

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from fakes import FixedClock
from plotroom.adapters.github import GitHubUnavailable, PullRequestFetcher, details
from plotroom.adapters.github.budget import RateBudget
from plotroom.adapters.github.enterprise import GitHubEnterprise
from plotroom.core.branch_updates import eligible_branch_update
from plotroom.core.github import GitHubSummary
from plotroom.core.github_projection import GitHubResource
from plotroom.core.merge_gate import load_gate_snapshot
from plotroom.core.outside_merge import MERGE_REVIEWED
from plotroom.core.snapshot import MIN_BOARD_BUDGET, render_snapshot
from test_github_scale import Host, rig
from test_merge_controller_e2e import NOW, REPO


async def test_terminal_audit_and_branch_updates_above_capacity(tmp_path: Path) -> None:
    host = Host(21)
    host.clock = FixedClock(datetime.fromisoformat(NOW))
    host.repo.pulls[20].path = "shared.py"
    host.repo.pulls[21].threads = 1
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        # The overlapping PR gets an update proposal even while all 21 are open.
        snapshot = await poll.ledger.run("system", lambda uow: load_gate_snapshot(uow, REPO, 20))
        update = eligible_branch_update(snapshot, poll.ledger.merge_gate_policy, host.clock.now())
        assert update
        assert update.head_sha == host.repo.pulls[20].head

        # An outside merge and a close take the two terminal slots on the next poll.
        host.clock.advance(2)
        host.repo.pulls[21].merge_commit = "d" * 40
        host.repo.pulls[1].closed = True
        await poll.cycle()
        assert {1, 21} <= host.individual
        audit = await poll.ledger.run(
            "system", lambda uow: uow.latest_event(MERGE_REVIEWED, fields={"number": 21})
        )
        assert audit is not None
        assert audit.fields["head_sha"] == host.repo.pulls[21].head
        assert await poll.event(19) == "MERGE"


async def test_unchanged_head_retries_pending_junit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = Host(3)
    read = details.fetch_checks
    pending = host.repo.pulls[2].head

    async def checks(*args: Any, **kwargs: Any) -> GitHubResource:
        result = await read(*args, **kwargs)
        if args[3] == pending and args[4] is None:
            first, *rest = result.records
            waiting = replace(first, details={**first.details, "junit_state": "pending"})
            return replace(result, records=(waiting, *rest))
        return result

    monkeypatch.setattr(details, "fetch_checks", checks)
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        await poll.cycle()
        assert host.individual == {2}
        await poll.cycle()
        assert not host.individual


@pytest.mark.parametrize("status", [200, 304])
async def test_foreign_page_link_cannot_move_a_validator_or_budget(status: int) -> None:
    first = GitHubEnterprise("https://ghes.example.com")
    second = GitHubEnterprise("https://other.example.com")
    budgets = [RateBudget(FixedClock()) for _ in range(3)]
    readers = [
        PullRequestFetcher(host.rest, REPO, budget, enterprise=host, scale_mode=True)
        for host, budget in zip((first, first, second), budgets, strict=True)
    ]
    calls: list[tuple[str | None, str | None]] = []

    def serve(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.host, request.headers.get("If-None-Match")))
        if len(calls) == 2:
            return httpx.Response(
                status,
                json=[] if status == 200 else None,
                headers={"Link": f'<{second.rest}/repos/{REPO}/pulls?page=2>; rel="next"'},
            )
        return httpx.Response(200, json=[], headers={"ETag": '"v1"'})

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        await readers[0].fetch(client, "fixture", None)
        with pytest.raises(GitHubUnavailable, match="unsafe pagination"):
            await readers[0].fetch(client, "fixture", None)
        for reader in readers[1:]:
            await reader.fetch(client, "fixture", None)
    assert calls == [
        ("ghes.example.com", None),
        ("ghes.example.com", '"v1"'),
        ("ghes.example.com", None),
        ("other.example.com", None),
    ]
    assert [budget.requests for budget in budgets] == [2, 1, 1]


def test_tight_snapshot_keeps_board_when_caller_details_do_not_fit() -> None:
    spend = RateBudget(FixedClock())
    for caller in ("cycle", "webhook", "confirm_gate", "ticket_tree"):
        with spend.calling(caller):
            spend.start()
    spend.progress = (140, 10)
    github = GitHubSummary(150, NOW, (), poll=spend.report())
    board = render_snapshot("fixture", 1, [], {}, MIN_BOARD_BUDGET, github=github)
    assert board["open_prs"] == 150
    assert board["github"]["poll"] == {"completed": 140, "deferred": 10, "details_omitted": True}


async def test_changed_head_behind_a_stale_list_validator_forces_reconciliation(
    tmp_path: Path,
) -> None:
    class StaleList(Host):
        def handle(self, request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/pulls") and "If-None-Match" in request.headers:
                self.trace.append(("/pulls", 304, 0, 0))
                return httpx.Response(304)
            return super().handle(request)

    host = StaleList(2)
    async with rig(tmp_path, host) as poll:
        await poll.cycle()
        host.repo.pulls[1].head_version += 1
        await poll.cycle()
        assert await poll.event(1) == "REFUSE"
        assert await poll.verdict(1, pinned=True) == "REFUSE"
        assert await poll.event(2) == "MERGE"
        await poll.cycle()
        assert host.trace[0][1] == 200
        assert host.individual == {1}
        assert await poll.verdict(1, pinned=True) == "MERGE"
