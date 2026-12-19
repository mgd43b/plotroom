"""Trust boundaries of a single GitHub Enterprise Server project."""

import json
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from conftest import write_config
from patience import start_daemon, stop_daemon
from plotroom.adapters.github import (
    GITHUB_API,
    GitHubRateLimited,
    GitHubUnavailable,
    PullRequestFetcher,
    repository_client,
)
from plotroom.adapters.github.app_credential import GitHubAppCredential
from plotroom.adapters.github.enterprise import GitHubEnterprise
from plotroom.adapters.github.issue_details import fetch_comments
from plotroom.adapters.github.job_logs import fetch_job_log
from plotroom.adapters.github.junit import _download, _download_url  # pyright: ignore[reportPrivateUsage]
from plotroom.adapters.github.junit_xml import JUnitEvidenceError
from plotroom.adapters.github.read import GitHubReadClient
from plotroom.adapters.store_sqlite import SqliteStore
from plotroom.app.config import Config, ConfigError, load_config
from plotroom.app.serve import Daemon
from test_github_app import CLIENT, INSTALLATION, PERMISSIONS, AppFixture
from test_github_app import app_fixture as app_fixture
from test_github_app import mounted_app_key as mounted_app_key
from test_github_token_ref import REFERENCE, FixtureResolver

ORIGIN = "https://ghes.example.com:8443"
REST = ORIGIN + "/api/v3"
REPO = "fixture/example"


def settings(directory: Path, options: str) -> Config:
    path = write_config(directory)
    with path.open("a") as file:
        file.write(f'[projects.demo.github]\nrepository = "{REPO}"\n{options}\n')
    return load_config(path, {})


@pytest.mark.parametrize(
    "value",
    [
        "https://999.9.99.9",
        "https://github.com",
        "https://api.github.com",
        "http://ghes.example.com",
        "https://",
        "https://x@ghes.example.com",
        "https://@ghes.example.com",
        "https://user:secret@ghes.example.com",
        "https://example.com/path",
        "https://example.com?",
        "https://example.com#secret",
        "https://example.com:",
        "https://example.com:0",
        "https://example.com:65536",
        "https://example.com:bad",
        "https://example.com%2F",
        "https://bad host",
        "https://bad\\host",
        "https://.example.com",
        "https://example.com/..",
    ],
)
def test_reject_unsafe_origin(tmp_path: Path, value: str) -> None:
    with pytest.raises(ConfigError, match="ghes_origin") as refused:
        settings(tmp_path, f"ghes_origin = {json.dumps(value)}")
    assert "secret" not in str(refused.value)


@pytest.mark.parametrize("option", ["api_url", "graphql_url", "web_url", "rest_url"])
def test_no_independent_ghes_base(tmp_path: Path, option: str) -> None:
    with pytest.raises(ConfigError):
        settings(tmp_path, f'ghes_origin = "{ORIGIN}"\n{option} = "https://other.example.com"')


def test_defaults_and_explicit_trust(tmp_path: Path) -> None:
    assert settings(tmp_path, "").github["demo"].api_url == GITHUB_API
    fixture = 'api_url = "http://127.0.0.1:9012"'
    assert settings(tmp_path, fixture).github["demo"].api_url == "http://127.0.0.1:9012"
    with pytest.raises(ConfigError):
        settings(
            tmp_path,
            fixture
            + '\n[projects.demo.github.app]\nclient_id="one"\ninstallation_id=1\nprivate_key_file="key"',
        )
    with pytest.raises(ConfigError):
        settings(tmp_path, f'api_url = "{REST}"')
    project = settings(tmp_path, 'ghes_origin = "https://GHES.example.com:8443/"').github["demo"]
    assert project.api_url == REST
    assert project.ghes_origin == ORIGIN


@pytest.mark.parametrize(
    "other",
    [
        "https://other.example.com",
        "https://ghes.example.com",
        "https://user@ghes.example.com:8443",
        "http://ghes.example.com:8443",
    ],
)
async def test_no_foreign_pagination_or_redirect(other: str) -> None:
    target = f"{other}/api/v3/repos/{REPO}/pulls?page=2"
    requests: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        assert str(request.url).startswith(f"{REST}/repos/{REPO}/")
        assert request.url.params["page"] == "1"
        assert request.headers["authorization"] == "Bearer synthetic"
        if request.url.path.endswith("/issues"):
            return httpx.Response(307, headers={"location": target})
        return httpx.Response(200, json=[], headers={"link": f'<{target}>; rel="next"'})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), follow_redirects=True
    ) as client:
        api = GitHubReadClient(REST, REPO, enterprise=GitHubEnterprise(ORIGIN))
        with pytest.raises(GitHubUnavailable):
            await PullRequestFetcher(REST, REPO, enterprise=GitHubEnterprise(ORIGIN)).fetch(
                client, "synthetic", None
            )
        with pytest.raises(GitHubUnavailable):
            await api.page(client, "synthetic", "/pulls", 1)
        with pytest.raises(GitHubUnavailable):
            await api.page(client, "synthetic", "/issues", 1)
    assert len(requests) == 3
    with pytest.raises(JUnitEvidenceError):
        _download_url(target, REST)


async def test_app_isolation_and_rejection(
    app_fixture: AppFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str]] = []
    clock = app_fixture.clock

    def handle(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        assert host in {"ghes.example.com", "other.example.com"}
        assert request.url.port == 8443
        path = request.url.path
        calls.append((host, path))
        auth = request.headers["authorization"]
        if path.startswith("/api/v3/app/installations/7"):
            assert len(auth.split(".")) == 3
            if request.method == "GET":
                return httpx.Response(200, json={"account": {"login": "Fixture"}})
            assert json.loads(request.content) == {
                "repositories": ["example"],
                "permissions": PERMISSIONS,
            }
            return httpx.Response(
                201,
                json={
                    "token": f"{host}-{len(calls)}",
                    "expires_at": (clock.now() + timedelta(seconds=60)).isoformat(),
                },
            )
        assert auth == "Bearer ghes.example.com-2"
        return httpx.Response(401)

    def app(origin: str, base: str) -> GitHubAppCredential:
        return GitHubAppCredential(
            CLIENT,
            INSTALLATION,
            app_fixture.key_file,
            REPO,
            base,
            clock,
            enterprise=GitHubEnterprise(origin),
        )

    for base in [GITHUB_API, REST.replace(":8443", ""), ORIGIN]:
        with pytest.raises(ValueError, match="trusted GHES"):
            app(ORIGIN, base)
    first = app(ORIGIN, REST)
    second = app(ORIGIN.replace("ghes", "other"), REST.replace("ghes", "other"))
    original = httpx.AsyncClient.__init__

    def connect(client: httpx.AsyncClient, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(handle)
        original(client, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", connect)
    token = await first.token()
    other = await second.token()
    assert token != other
    assert len(calls) == 4
    async with repository_client(first) as client:
        await client.get(REST + f"/repos/{REPO}", headers={"Authorization": f"Bearer {token}"})
    assert await first.token() != token
    assert await second.token() == other
    assert len(calls) == 7
    clock.advance(61)
    assert await second.token() != other
    assert len(calls) == 9


@pytest.mark.parametrize("legacy", [True, False])
async def test_restart_is_bound_before_credentials(
    tmp_path: Path, legacy: bool, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def offline(*args: Any, **kwargs: Any) -> None:
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", offline)
    options = f'token_ref = "{REFERENCE}"\nwebhook_secret_ref = "{REFERENCE}"\n'
    root = tmp_path / "data"
    root.mkdir()
    resolver = FixtureResolver()
    if legacy:
        store = SqliteStore("demo", root)
        await store.migrate()
        await store.close()
        with sqlite3.connect(root / "demo.db") as db:
            db.execute(
                "INSERT INTO github_fetch_cursors (repository,resource,watermark,as_of,generation) VALUES (?,?,?,?,?)",
                (REPO, "pull_requests", "", "2026-11-22T12:00:00Z", 3),
            )

    async def check(origin: str, allowed: bool) -> None:
        option = "api_url" if origin.startswith("http:") else "ghes_origin"
        config = settings(tmp_path, options + (f'{option} = "{origin}"' if origin else ""))
        daemon = Daemon(config, secret_resolvers={"op": resolver})
        task, _ = await start_daemon(daemon)
        try:
            assert ("demo" in daemon.ledgers) is allowed
            if allowed and legacy:
                cursor = await daemon.ledgers["demo"].fetch_cursor(REPO, "pull_requests")
                assert cursor
                assert cursor.generation == 3
        finally:
            await stop_daemon(daemon, task)
        assert (
            any("fresh project" in getattr(r, "reason", "") for r in caplog.records) is not allowed
        )
        caplog.clear()

    old = "" if legacy else ORIGIN
    if not legacy:
        await check(old, True)
        resolver.calls.clear()
    for change in (
        [ORIGIN, "http://127.0.0.1:9012"]
        if legacy
        else ["", "https://other.example.com", "https://ghes.example.com"]
    ):
        await check(change, False)
        assert not resolver.calls
    await check(old, True)
    with sqlite3.connect(root / "demo.db") as db:
        assert db.execute(
            "SELECT count(*) FROM events WHERE kind='github.origin_bound'"
        ).fetchone() == (1,)


@pytest.mark.parametrize(
    ("code", "failure"),
    [
        (400, "HTTP 400"),
        (410, "HTTP 410"),
        (404, "endpoint unavailable"),
        (401, "authentication"),
        (403, "authentication"),
        (429, "rate limit"),
    ],
)
async def test_capabilities_are_safe_and_operation_specific(code: int, failure: str) -> None:
    api = GitHubReadClient(REST, REPO, enterprise=GitHubEnterprise(ORIGIN))

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            code,
            headers={
                "x-github-enterprise-version": "3.20.1",
                "x-github-api-version-selected": "synthetic",
            },
            json={"message": "synthetic unsupported API version"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(GitHubUnavailable):
            await api.get(client, "synthetic", "/actions/runs")
    assert api.capabilities is not None
    result = api.capabilities.report()
    assert result["host"] == "ghes.example.com:8443"
    assert result["enterprise_version"] == "3.20.1"
    assert result["rest_version"] == "unknown"
    assert result["failures"]["actions/runs"] == failure
    assert "synthetic" not in repr(result)


@pytest.mark.parametrize(
    ("status", "selected", "reason"),
    [
        (400, "2026-03-10", "HTTP 400"),
        (410, "2026-02-30", "HTTP 410"),
        (410, "2022-11-28", "unsupported API version"),
        (200, "synthetic", "invalid API version header"),
    ],
)
async def test_rest_version_diagnosis_needs_evidence(
    status: int, selected: str, reason: str
) -> None:
    enterprise = GitHubEnterprise(ORIGIN)

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers={"X-GitHub-Api-Version-Selected": selected}, json=[])

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(GitHubUnavailable):
            await GitHubReadClient(REST, REPO, enterprise=enterprise).get(
                client, "fixture", "/issues"
            )
    assert enterprise.report()["failures"] == {"issues": reason}


def test_version_diagnosis_requires_the_request() -> None:
    host = GitHubEnterprise(ORIGIN)
    host.observe(
        "issues", httpx.Response(410, headers={"X-GitHub-Api-Version-Selected": "2022-11-28"})
    )
    assert host.report()["failures"] == {"issues": "HTTP 410"}


async def test_mismatched_rest_version_cannot_supply_evidence() -> None:
    enterprise = GitHubEnterprise(ORIGIN)

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"X-GitHub-Api-Version-Selected": "2022-11-28"}, json=[])

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(GitHubUnavailable, match="unsupported API version"):
            await PullRequestFetcher(REST, REPO, enterprise=enterprise).fetch(
                client, "synthetic", None
            )
        with pytest.raises(GitHubUnavailable, match="unsupported API version"):
            await GitHubReadClient(REST, REPO, enterprise=enterprise).page(
                client, "synthetic", "/issues", 1
            )
    assert enterprise.report()["failures"] == {
        "pull list": "unsupported API version",
        "issues": "unsupported API version",
    }


@pytest.mark.parametrize("mode", ["owner", "redirect", "mint_redirect"])
async def test_signed_requests_never_follow_redirects_or_mint_for_another_owner(
    app_fixture: AppFixture,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if mode == "owner":
            return httpx.Response(200, json={"account": {"login": "another-owner"}})
        if mode == "mint_redirect" and request.method == "GET":
            return httpx.Response(200, json={"account": {"login": "fixture"}})
        return httpx.Response(307, headers={"Location": "https://other.example.com/redirect"})

    original = httpx.AsyncClient.__init__

    def connect(client: httpx.AsyncClient, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(handle)
        original(client, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", connect)
    app = GitHubAppCredential(
        CLIENT,
        INSTALLATION,
        app_fixture.key_file,
        REPO,
        REST,
        app_fixture.clock,
        enterprise=GitHubEnterprise(ORIGIN),
    )
    with pytest.raises(GitHubUnavailable):
        await app.token()
    installation = REST + "/app/installations/7"
    assert calls == (
        [installation, installation + "/access_tokens"]
        if mode == "mint_redirect"
        else [installation]
    )


@pytest.mark.parametrize("source", ["artifact", "log"])
@pytest.mark.parametrize(
    "destination",
    [
        ORIGIN,
        "https://other.example.com",
        "https://@ghes.example.com:8443",
        "https://results-receiver.actions.githubusercontent.com",
    ],
)
async def test_signed_download_boundaries(
    monkeypatch: pytest.MonkeyPatch, source: str, destination: str
) -> None:
    location = destination + "/signed/file?sig=opaque"
    api = GitHubReadClient(REST, REPO, enterprise=GitHubEnterprise(ORIGIN))
    seen: list[str] = []

    def redirect(request: httpx.Request) -> httpx.Response:
        path = "/actions/artifacts/7/zip" if source == "artifact" else "/actions/jobs/7/logs"
        assert str(request.url) == api.endpoint + path
        assert request.headers["authorization"] == "Bearer synthetic"
        return httpx.Response(302, headers={"Location": location, "Set-Cookie": "fixture=session"})

    async def download(
        transport: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        seen.append(str(request.url))
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        return httpx.Response(200, stream=httpx.ByteStream(b"fixture"))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", download)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(redirect), follow_redirects=True
    ) as client:

        async def fetch() -> bytes:
            if source == "log":
                return (await fetch_job_log(api, client, "synthetic", 7))["text"].encode()
            value = await api.artifact_location(client, "synthetic", 7)
            return await _download(_download_url(value, REST), 7)

        if destination == ORIGIN:
            assert await fetch() == b"fixture"
            assert seen == [location]
        else:
            with pytest.raises(JUnitEvidenceError):
                await fetch()
            assert not seen


async def test_unchanged_cloud_reads_without_enterprise_setting(tmp_path: Path) -> None:
    config = settings(tmp_path, "").github["demo"]
    assert config.ghes_origin is None
    assert config.merge_gate_policy.github_host is None
    trace: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        trace.append(str(request.url.copy_with(query=None)))
        assert request.headers["authorization"] == "Bearer synthetic"
        assert request.headers["X-GitHub-Api-Version"] == "2026-03-10"
        if request.method == "POST":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "repository": {
                            "pullRequest": {
                                "headRefOid": "abc",
                                "reviewThreads": {
                                    "totalCount": 0,
                                    "nodes": [],
                                    "pageInfo": {"hasNextPage": False},
                                },
                            }
                        }
                    }
                },
            )
        return httpx.Response(200, json=[])

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        fetcher = PullRequestFetcher(config.api_url, config.repository)
        assert await fetcher.fetch(client, "synthetic", None) == ()
        api = GitHubReadClient(config.api_url, config.repository)
        assert [row async for row in api.review_threads(client, "synthetic", 1, "abc")] == []
    assert trace == [f"https://api.github.com/repos/{REPO}/pulls", "https://api.github.com/graphql"]


@pytest.mark.parametrize("path", ["/../../../../../../web", "/%2e%2e/%2e%2e/%2e%2e/%2e%2e/web"])
async def test_auth_stays_under_the_rest_base(path: str) -> None:
    def unexpected(request: httpx.Request) -> httpx.Response:
        pytest.fail("must reject normalized web paths before sending credentials")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as client:
        api = GitHubReadClient(REST, REPO, enterprise=GitHubEnterprise(ORIGIN))
        with pytest.raises(GitHubUnavailable):
            await api.get(client, "synthetic", path)


@pytest.mark.parametrize(
    "other",
    [
        ORIGIN,
        "https://other.example.com",
        "https://ghes.example.com",
        "https://user@ghes.example.com:8443",
    ],
)
async def test_deleted_comment_user_does_not_bypass_issue_origin_checks(other: str) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "issue_url": f"{other}/api/v3/repos/{REPO}/issues/7",
                    "id": 1,
                    "user": None,
                    "body": "fixture",
                    "created_at": "2026-01-01T00:00:00Z",
                    "updated_at": "2026-01-01T00:00:00Z",
                }
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        api = GitHubReadClient(REST, REPO, enterprise=GitHubEnterprise(ORIGIN))
        if other == ORIGIN:
            (comment,), _ = await fetch_comments(api, client, "synthetic", "", frozenset({7}))
            assert "author" not in comment.fields
        else:
            with pytest.raises(GitHubUnavailable):
                await fetch_comments(api, client, "synthetic", "", frozenset({7}))


async def test_status_failures_only_clear_on_matching_recovery() -> None:
    enterprise = GitHubEnterprise(ORIGIN)
    api = GitHubReadClient(REST, REPO, enterprise=enterprise)
    failures = {"/deployments/5/statuses", "/commits/abc/statuses"}

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix(f"/api/v3/repos/{REPO}")
        return httpx.Response(404 if path in failures else 200, json=[])

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        for path in failures:
            with pytest.raises(GitHubUnavailable):
                await api.get(client, "synthetic", path)
        await api.get(client, "synthetic", "/commits/def/statuses")
        assert enterprise.report()["failures"] == {
            "commit statuses": "endpoint unavailable",
            "deployment statuses": "endpoint unavailable",
        }
        failures.clear()
        await api.get(client, "synthetic", "/deployments/5/statuses")
        assert enterprise.report()["failures"] == {"commit statuses": "endpoint unavailable"}
        await api.get(client, "synthetic", "/commits/abc/statuses")
        assert enterprise.report()["failures"] == {}


@pytest.mark.parametrize(
    "missing",
    ["totalCount", "nodes", "pageInfo", "hasNextPage", "id", "isResolved", "path", "line"],
)
async def test_partial_thread_page_reports_failure_until_same_pr_recovers(missing: str) -> None:
    enterprise = GitHubEnterprise(ORIGIN)
    api = GitHubReadClient(REST, REPO, enterprise=enterprise)
    broken = {1, 2}

    def respond(request: httpx.Request) -> httpx.Response:
        node: dict[str, Any] = {
            "id": "sample",
            "isResolved": True,
            "path": "fixture.py",
            "line": None,
        }
        page = {"hasNextPage": False, "endCursor": None}
        threads: dict[str, Any] = {"totalCount": 1, "nodes": [node], "pageInfo": page}
        if json.loads(request.content)["variables"]["number"] in broken:
            for part in (threads, node, page):
                part.pop(missing, None)
        return httpx.Response(
            200,
            json={
                "data": {
                    "repository": {"pullRequest": {"headRefOid": "sha", "reviewThreads": threads}}
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:

        async def read(pr: int) -> None:
            assert (
                len([row async for row in api.review_threads(client, "synthetic", pr, "sha")]) == 1
            )

        for pr in broken:
            with pytest.raises(GitHubUnavailable, match="field unavailable"):
                await read(pr)
        await read(3)
        broken.clear()
        await read(1)
        assert enterprise.report()["failures"] == {
            "GraphQL review threads": "GraphQL field unavailable"
        }
        await read(2)
        assert enterprise.report()["failures"] == {}


@pytest.mark.parametrize(
    ("method", "operation"), [("GET", "App installation"), ("POST", "App token")]
)
async def test_app_secondary_rate_limit_is_not_an_authentication_error(
    app_fixture: AppFixture, monkeypatch: pytest.MonkeyPatch, method: str, operation: str
) -> None:
    enterprise = GitHubEnterprise(ORIGIN)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == method:
            return httpx.Response(
                403, json={"message": "You have exceeded a secondary rate limit."}
            )
        return httpx.Response(200, json={"account": {"login": "fixture"}})

    original = httpx.AsyncClient.__init__

    def connect(client: httpx.AsyncClient, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(handle)
        original(client, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", connect)
    app = GitHubAppCredential(
        CLIENT,
        INSTALLATION,
        app_fixture.key_file,
        REPO,
        REST,
        app_fixture.clock,
        enterprise=enterprise,
    )
    with pytest.raises(GitHubRateLimited):
        await app.token()
    assert enterprise.report()["failures"] == {operation: "rate limit"}
