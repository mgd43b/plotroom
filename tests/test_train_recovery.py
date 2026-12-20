"""An interrupted reader must preserve the last complete observation of an admitted PR."""

from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from fakes import FixedClock
from plotroom.adapters.github import (
    GITHUB_API,
    GitHubPoller,
    LocalGitHubCredential,
    PullRequestFetcher,
    parse_pull,
)
from plotroom.adapters.github.details import GitHubDetailPoller
from plotroom.adapters.github.pr_details import fetch_files
from plotroom.adapters.github.read import GitHubReadClient
from plotroom.adapters.store_sqlite.migrate import alembic_config
from plotroom.core.actions import Action
from plotroom.core.github import apply_pull_read
from plotroom.core.github_projection import FILES
from plotroom.core.trains import TRAIN_CHANGED
from test_github import pull
from test_github_details import MAIN_SHA, NOW, REPO
from test_merge_gate_main import CHECKED_AT
from test_migrations import _migrations_at  # pyright: ignore[reportPrivateUsage]
from test_train_holds import FAIL, KEY, OWNER
from test_train_holds import project as routed_board
from test_trains import FIRST, INDEPENDENT, project, sha, stack


@pytest.mark.parametrize(
    "path", ["control", "omitted", "interrupted", "details", "upgrade", "closed", "injected"]
)
async def test_admitted_member_at_unwind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    with monkeypatch.context() as patch:
        if path == "upgrade":
            # Seed an actual stack on the first schema supporting train admission.
            prior = alembic_config(_migrations_at(tmp_path / "prior", "0035"))
            patch.setattr("plotroom.adapters.store_sqlite.store.alembic_config", lambda: prior)
        async with project(tmp_path) as queue:
            await stack(queue)
            await queue.uow.save_lane(OWNER)
            original = await queue.uow.pull_request(REPO, 3)
            assert original
            assert original.complete

    clock = FixedClock(CHECKED_AT)
    trace: list[Action] = []
    credential = LocalGitHubCredential("TOKEN", {"TOKEN": "fixture"}, None)
    row = pull(number=3, head=sha(3), head_repository=REPO, seconds=1)
    row["head"]["ref"] = "work/3"
    if path == "closed":
        row["state"] = "closed"
    observation = parse_pull(row)
    async with routed_board(tmp_path, clock, trace) as (ledger, _):
        if path == "injected":
            await ledger.run(
                "system", lambda u: u.save_pull_request(replace(original, complete=False))
            )
        elif path == "details":
            api = GitHubReadClient(GITHUB_API, REPO)
            details = GitHubDetailPoller(ledger, clock, api, credential)
            reads: list[str] = []

            def fail_files(request: httpx.Request) -> httpx.Response:
                reads.append(request.url.path)
                if request.url.path.endswith("/files"):
                    return httpx.Response(503)
                base = {"ref": "trunk", "sha": MAIN_SHA}
                return httpx.Response(
                    200, json={**row, "updated_at": NOW, "base": base, "changed_files": 1}
                )

            async with httpx.AsyncClient(transport=httpx.MockTransport(fail_files)) as client:
                await details._refresh(  # pyright: ignore[reportPrivateUsage]
                    FILES,
                    "3",
                    lambda _: fetch_files(api, client, "fixture", original),
                    pulls=(3,),
                    pull=original,
                )
            assert reads[-1].endswith("/pulls/3/files")
            files = await ledger.github_resource(REPO, FILES, "3")
            assert files is not None
            assert not files.complete
        elif path != "upgrade":

            def respond(request: httpx.Request) -> httpx.Response:
                if path == "interrupted":
                    if request.url.params["page"] == "1":
                        link = f'<{request.url.copy_set_param("page", "2")}>; rel="next"'
                        return httpx.Response(
                            200, json=[pull(number=9, seconds=2)], headers={"Link": link}
                        )
                    return httpx.Response(200, json=[{**row, "head": {}}])
                return httpx.Response(200, json=[] if path == "omitted" else [row])

            poller = GitHubPoller(
                ledger,
                clock,
                REPO,
                credential,
                PullRequestFetcher(GITHUB_API, REPO),
                1,
            )
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                assert await poller.poll(client) == (path != "interrupted")
            if path == "interrupted":
                assert await ledger.pull_request(REPO, 9)  # The first page committed.

    expected = [1, 4] if path in ("closed", "injected") else [1, 3, 4]
    for replay in (False, True):
        async with routed_board(tmp_path, clock, trace) as (ledger, runtime):
            await ledger.initialize_overlaps()
            member = await ledger.pull_request(REPO, 3)
            assert member
            assert member.complete == (replay or path != "injected")
            assert member.state == observation.state
            if not replay and path in ("omitted", "interrupted", "details", "upgrade"):
                assert member == original
            elif path != "injected" or replay:
                assert member.updated_at == observation.updated_at
            await ledger.train_result("clerk", FIRST, FAIL)
            transitions = [
                e
                for e in await ledger.events_after(0)
                if e.kind == TRAIN_CHANGED and e.fields["state"] in ("failed", "discarded", "stale")
            ]
            [failure] = [e for e in transitions if e.fields["state"] == "failed"]
            [(removed, disposition)] = [
                (event, m["disposition"])
                for event in transitions
                for m in event.fields["members"]
                if m["pr"] == 3
            ]
            # A confirmed close invalidates the child before the parent fails.
            assert (removed.seq < failure.seq) == (path == "closed")
            assert disposition == ("queued" if 3 in expected else "closed")
            assert (await ledger.train_status("clerk"))["waiting"] == expected
            await ledger.run("system", lambda u: apply_pull_read(u, REPO, observation, NOW))
            status = await ledger.train_status("clerk")
            assert status["waiting"] == expected
            assert status["active"] == [INDEPENDENT.candidate_sha]
            assert await runtime.run_one_action() == (not replay)
            assert [action.key for action in trace] == [KEY]
