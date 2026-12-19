"""Exercise the daemon's read paths against a single HTTPS enterprise double."""

import base64
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from conftest import BRIEF_TICKET_BODY, authenticated_client, make_brief_ticket, write_config
from fakes import FixedClock
from patience import start_daemon, stop_daemon
from plotroom.app.config import load_config
from plotroom.app.serve import Daemon
from plotroom.app.tokens import TokenRegistry
from plotroom.core.github_projection import CHECKS
from test_epic7_e2e import FIRST_GOAL, HUMAN, RECENT, comment, issue
from test_github_app import PERMISSIONS
from test_github_app import mounted_app_key as mounted_app_key
from test_github_ghes import ORIGIN, REST
from test_github_token_ref import REFERENCE, FixtureResolver, files_holding
from test_merge_controller_e2e import API, LATER, MAIN, REPO, Pull, Repository, call, next_items
from test_merge_controller_e2e import repository as repository

PAT = "synthetic-enterprise-pat"
INSTALLATION = "synthetic-installation"
PREFIX = f"/api/v3/repos/{REPO}"
SIGNED = "opaque-download-signature"


class Enterprise:
    def __init__(self, repo: Repository, token: str) -> None:
        self.repo = repo
        self.delegate = repo.handle
        self.token = token
        self.trace: list[str] = []
        self.signed: set[str] = set()
        self.missing_threads = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.scheme == "https"
        assert request.url.host == "ghes.example.com"
        assert request.url.port == 8443
        path = request.url.path
        self.trace.append(path)
        if path == "/signed/log":
            assert "authorization" not in request.headers
            assert request.url.params["sig"] == SIGNED
            return httpx.Response(200, stream=httpx.ByteStream(b"build failed\n"))
        auth = request.headers["authorization"]
        if path.startswith("/api/v3/app/installations/7"):
            assert self.token == INSTALLATION
            assert auth.startswith("Bearer ")
            assert len(auth.split(".")) == 3
            self.signed.add(auth.removeprefix("Bearer "))
            if path == "/api/v3/app/installations/7":
                assert request.method == "GET"
                return httpx.Response(200, json={"account": {"login": "fixture"}})
            assert path == "/api/v3/app/installations/7/access_tokens"
            assert request.method == "POST"
            assert json.loads(request.content) == {
                "repositories": ["epic4"],
                "permissions": PERMISSIONS,
            }
            return httpx.Response(
                201,
                json={
                    "token": INSTALLATION,
                    "expires_at": (datetime.fromisoformat(LATER) + timedelta(hours=1)).isoformat(),
                },
            )
        assert auth == f"Bearer {self.token}"
        if path == "/api/graphql":
            assert request.method == "POST"
            if self.missing_threads and "reviewThreads" in json.loads(request.content)["query"]:
                return httpx.Response(
                    200, json={"errors": [{"message": "unknown field " + self.token}], "data": {}}
                )
            mapped = "/graphql"
        else:
            assert request.method == "GET"
            assert path.startswith(PREFIX)
            rest = path.removeprefix(PREFIX)
            if rest == "/pulls":
                if request.url.params["page"] == "1":
                    return httpx.Response(
                        200,
                        json=[self.repo.pulls[1].row()],
                        headers={
                            "link": f'<{REST}/repositories/7/pulls?page=2>; rel="next"',
                            "X-GitHub-Enterprise-Version": "3.20.1",
                            "X-GitHub-Api-Version-Selected": "2026-03-10",
                        },
                    )
                assert request.url.params["page"] == "2"
                return httpx.Response(200, json=[self.repo.pulls[2].row()])
            if rest == "/actions/jobs/42/logs":
                return httpx.Response(
                    302, headers={"location": f"{ORIGIN}/signed/log?sig={SIGNED}"}
                )
            if rest == "/branches/main":
                return httpx.Response(
                    200, json={"commit": {"sha": MAIN, "commit": {"tree": {"sha": MAIN}}}}
                )
            if rest.startswith("/git/"):
                return self.tickets(rest, "recursive" in request.url.params)
            comments = [
                {
                    **comment(3, 31, "Choose a branch?", "editor", RECENT),
                    "issue_url": f"{REST}/repos/{REPO}/issues/3",
                },
                {
                    **comment(3, 32, "Use main.", HUMAN, LATER),
                    "issue_url": f"{REST}/repos/{REPO}/issues/3",
                },
            ]
            routes: dict[str, Any] = {
                "/issues": [issue(3, comments=2, assignee=HUMAN)],
                "/issues/comments": comments,
                "/issues/3/comments": comments,
                "/issues/3": issue(3, comments=2, assignee=HUMAN),
                "/issues/3/sub_issues": [],
                "/issues/3/dependencies/blocked_by": [],
                "/milestones": [{"number": 1, "title": "Fixture", "state": "open"}],
            }
            if rest in routes:
                return httpx.Response(200, json=routes[rest])
            mapped = path.removeprefix("/api/v3")
        # Reuse the established controller double only after checking the actual destination.
        response = self.delegate(
            httpx.Request(
                request.method,
                API + mapped,
                params=request.url.params,
                content=request.content,
                headers={"Authorization": "Bearer fixture"},
            )
        )
        if path.endswith("/check-runs") and response.status_code == 200:
            data = response.json()
            for check in data["check_runs"]:
                check["html_url"] = "https://untrusted.example.com/" + SIGNED
                check["details_url"] = "https://untrusted.example.com/" + SIGNED
                if check["conclusion"] == "failure":
                    check["details_url"] = ORIGIN + "/private/" + SIGNED
                    check["pull_requests"] = [{"number": 2}]
                    check["html_url"] = f"{ORIGIN}/{REPO}/actions/runs/41/job/42"
            return httpx.Response(200, json=data)
        return response

    @staticmethod
    def tickets(path: str, recursive: bool) -> httpx.Response:
        tree = "b" * 40
        blobs = {
            "epic-brief.md": b"---\ntype: epic\n---\n",
            "tickets/story-fixture-ticket.md": BRIEF_TICKET_BODY.encode(),
        }
        rows: list[dict[str, Any]]
        if path == f"/git/trees/{MAIN}":
            rows = [{"type": "tree", "path": "epic-brief", "sha": tree}]
        elif path == f"/git/trees/{tree}" and not recursive:
            rows = [{"type": "tree", "path": "tickets", "sha": "c" * 40}]
        else:
            rows = []
            for index, (name, content) in enumerate(blobs.items(), 1):
                sha = f"{index:040x}"
                if path == f"/git/blobs/{sha}":
                    return httpx.Response(
                        200,
                        json={
                            "encoding": "base64",
                            "size": len(content),
                            "content": base64.b64encode(content).decode(),
                        },
                    )
                rows.append(
                    {
                        "type": "blob",
                        "mode": "100644",
                        "path": name,
                        "size": len(content),
                        "sha": sha,
                    }
                )
            assert path == f"/git/trees/{tree}"
        return httpx.Response(200, json={"tree": rows, "truncated": False})


@pytest.mark.parametrize("mode", ["env", "file", "ref", "app"])
async def test_enterprise_tools(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repository: Repository,
    mounted_app_key: tuple[Path, rsa.RSAPublicKey],
    mode: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("PLOTROOM_DEMO_GITHUB_TOKEN", raising=False)
    _, installation = make_brief_ticket(tmp_path)
    config = write_config(tmp_path)
    key, _ = mounted_app_key
    options = ""
    if mode == "env":
        monkeypatch.setenv("PLOTROOM_DEMO_GITHUB_TOKEN", PAT)
    elif mode == "ref":
        options = f'token_ref = "{REFERENCE}"'
    elif mode == "file":
        (tmp_path / "pat").write_text(PAT)
        options = 'token_file = "pat"'
    else:
        options = f"""[projects.demo.github.app]
client_id = "Iv1.fixture"
installation_id = 7
private_key_file = "{key}"
"""
    with config.open("a") as output:
        output.write(
            f"""human_login = "{HUMAN}"
github_ticket_tree = "epic-brief"
bmad_installation = "{installation}"

[projects.demo.workers.beta]
[projects.demo.workers.alpha]

[projects.demo.github]
repository = "{REPO}"
ghes_origin = "{ORIGIN}"
ci_workflow = "ci.yml"
min_checks = 2
{options}
"""
        )
    cfg = load_config(config, {})
    tokens = TokenRegistry(cfg.data_dir)
    orch = tokens.issue("demo", "orchestrator", local=False).bearer
    clerk = tokens.issue("demo", "clerk", local=False).bearer
    worker = tokens.issue("demo", "worker:alpha", local=False).bearer
    provider = Enterprise(repository, INSTALLATION if mode == "app" else PAT)
    repository.add(Pull(1), Pull(2, checks=("failure", "success")))
    monkeypatch.setattr(repository, "handle", provider.handle)
    original = httpx.AsyncHTTPTransport.handle_async_request

    async def route(transport: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        if request.url.host == "127.0.0.1" and request.url.path == "/mcp":
            return await original(transport, request)
        return provider.handle(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", route)
    resolver = FixtureResolver(PAT)
    daemon = Daemon(
        cfg, clock=FixedClock(datetime.fromisoformat(LATER)), secret_resolvers={"op": resolver}
    )
    caplog.set_level(logging.INFO)
    task, port = await start_daemon(daemon)
    try:
        url = f"http://127.0.0.1:{port}/mcp"
        async with (
            authenticated_client(url, orch) as admin,
            authenticated_client(url, clerk) as reviewer,
            authenticated_client(url, worker) as lane,
        ):
            for i in (1, 2):
                await call(
                    admin,
                    "lane_start",
                    request_id=f"start{i}",
                    lane=f"lane{i}",
                    worker="alpha" if i == 1 else "beta",
                    work_items=[],
                    branch=f"pr-{i}",
                )
            await call(admin, "goal_set", request_id="coverage", name="coverage", text=FIRST_GOAL)
            await repository.refresh()
            ledger = daemon.ledgers["demo"]
            info = (await call(admin, "snapshot"))["github"]["capabilities"]
            assert info == {
                "host": "ghes.example.com:8443",
                "enterprise_version": "3.20.1",
                "rest_version": "2026-03-10",
                "failures": {},
            }
            assert {p["number"] for p in (await call(admin, "prs", state="open"))["pulls"]} == {
                1,
                2,
            }
            pull = repository.pulls[1]
            assert (await call(reviewer, "merge_gate", pr=1, expected_head_sha=pull.head))[
                "verdict"
            ] == "MERGE"
            assert any(
                f"--repo ghes.example.com:8443/{REPO} " in item["context"]["command"]
                for item in await next_items(reviewer, "merge_ready")
            )
            assert (await call(admin, "pr_ci", pr=2))["head_sha"] == repository.pulls[2].head
            assert (await call(admin, "ci_log", job=42))["lines"] == ["build failed"]
            checks = await ledger.github_resource(REPO, CHECKS, repository.pulls[2].head)
            assert checks
            assert checks.records[0].details["run_url"] == f"{ORIGIN}/{REPO}/actions/runs/41/job/42"
            assert (await call(admin, "goal", name="coverage"))["done"]
            assert (
                BRIEF_TICKET_BODY
                in (await call(admin, "brief", work_item="1", worker="alpha"))["brief"]
            )
            ask = await call(
                admin,
                "ask",
                request_id="ask",
                issue=3,
                comment_id=31,
                text="Choose a branch?",
                options=["main", "release"],
            )
            decision = await call(
                admin,
                "decide",
                request_id="decide",
                who=HUMAN,
                exact_words="Use main.",
                governs=[f"{REPO}#3"],
                settles=[ask["ask_id"]],
                where_ref={
                    "kind": "github_comment",
                    "repository": REPO,
                    "issue": 3,
                    "comment_id": 32,
                },
            )
            assert decision["decision_id"]
            await call(
                lane,
                "lane_ready",
                request_id="ready",
                lane="lane1",
                pr=1,
                head_sha=pull.head,
                checklist=[{"step": "Smoke", "owner": "alpha", "ref": "smoke"}],
            )
            provider.missing_threads = True
            await repository.refresh()
            assert (await call(reviewer, "merge_gate", pr=1))["verdict"] == "REFUSE"
            report = (await call(admin, "snapshot"))["github"]["capabilities"]
            assert report["failures"]["GraphQL review threads"] == "GraphQL field unavailable"
            provider.missing_threads = False
            pull.merge_commit = "e" * 40
            await repository.refresh()
            merged = await ledger.pull_request(REPO, 1)
            assert merged
            assert merged.merged_by == "fixture-merger"
            await call(lane, "checklist_done", lane="lane1", step="Smoke", request_id="smoke")
            assert (await call(admin, "snapshot", lane="lane1"))["checklist"]["steps"][0][
                "completion_ref"
            ] is not None
    finally:
        await stop_daemon(daemon, task)
    assert resolver.calls == ([REFERENCE] if mode == "ref" else [])
    assert provider.trace.count("/api/v3/app/installations/7/access_tokens") == int(mode == "app")
    assert "/signed/log" in provider.trace
    assert "/api/graphql" in provider.trace
    assert any("/git/blobs/" in path for path in provider.trace)
    for secret in (PAT, INSTALLATION, SIGNED, *provider.signed):
        assert secret not in caplog.text
        assert not files_holding(cfg.data_dir, secret)


@pytest.mark.parametrize(
    "url",
    [
        REST,
        "https://other.example.com",
        "http://other.example.com",
        "http://[::1]extra:8000",
        "http://127.0.0.1:0",
        "http://user@127.0.0.1:8000",
    ],
)
def test_readers_require_explicit_trust(url: str) -> None:
    from plotroom.adapters.github import PullRequestFetcher
    from plotroom.adapters.github.read import GitHubReadClient
    from plotroom.app.config import GitHubConfig

    with pytest.raises(ValueError, match="GitHub API"):
        GitHubConfig(REPO, None, url, 60)
    with pytest.raises(ValueError, match="GitHub API"):
        GitHubReadClient(url, REPO)
    with pytest.raises(ValueError, match="GitHub API"):
        PullRequestFetcher(url, REPO)
