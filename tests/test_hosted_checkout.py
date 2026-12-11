"""``plotroom connect --report-checkout`` and ``--token-id`` with a hosted daemon's ``--url``.

The hosted daemon is a real one behind HTTPS on a name that is not loopback. Only the proxy's name
lookup is replaced, so that the name reaches this machine.
"""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from conftest import child_env
from gitrepo import add_worktree, git, make_repository
from patience import HANG_GUARD, hang_guard
from plotroom.adapters.mcp.checkout import read_report
from plotroom.adapters.mcp.proxy import DIRECTORY_HEADER, EndpointError, StdioProxy
from plotroom.adapters.mcp.server import build_app
from plotroom.app.cli import EXIT_CONFIG, EXIT_FAILURE, EXIT_REFUSE, main
from plotroom.app.tokens import (
    IssuedToken,
    TokenError,
    TokenRegistry,
    local_token_path,
    select_token_by_id,
)
from plotroom.core.lane_binding import SessionCheckout
from plotroom.core.roles import within_binding
from rawproxy import RawProxy, spawn_proxy
from slow_server import serving_app
from test_lane_binding import open_ledger, seed, seed_pulls, two_lanes
from test_lane_sessions import PULLS, Session, work_own_lane
from test_proxy import Output, client_for, lines, modern, result_for
from tls import TlsFiles, make_tls

pytestmark = pytest.mark.usefixtures("token_home")

HOST = "plotroom.example.org"
REMOTE = f"https://{HOST}/mcp"
_RESOLVER = f"""
import socket
_lookup = socket.getaddrinfo
def getaddrinfo(host, *args, **kwargs):
    if host in ({HOST!r}, {HOST.encode()!r}):
        host = "127.0.0.1"
    return _lookup(host, *args, **kwargs)
socket.getaddrinfo = getaddrinfo
"""


@dataclass
class Recorder:
    """The headers of every request that reached the daemon's side of the TLS endpoint."""

    app: ASGIApp
    seen: list[Headers] = field(default_factory=lambda: [])

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            self.seen.append(Headers(scope=scope))
        await self.app(scope, receive, send)

    def reports(self) -> list[str]:
        """Each header about the client's filesystem, the directory and the checkout alike."""
        return [name for headers in self.seen for name in headers if name.startswith("x-plotroom-")]


@dataclass
class Hosted:
    url: str
    env: dict[str, str]
    recorder: Recorder
    tokens: TokenRegistry
    agent: IssuedToken
    main: Path
    a: Path
    b: Path

    log: Path  # what the proxies wrote to stderr

    async def connect(
        self, cwd: Path, *args: str, token: IssuedToken | None = None, url: str | None = None
    ) -> Session:
        token_id = (token or self.agent).token_id
        return Session(
            await spawn_proxy(
                "--url",
                url or self.url,
                "--token-id",
                token_id,
                *args,
                env=self.env,
                cwd=cwd,
                launcher=("sh", "-c", 'exec "$@" 2>>"$0"', str(self.log)),
            )
        )

    async def run(self, command: str, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        return await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-m", "plotroom", command, "--url", self.url, *args],
            env={**child_env(), **self.env},
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=HANG_GUARD,
            check=False,
        )


@pytest.fixture
async def hosted(tmp_path: Path) -> AsyncGenerator[Hosted]:
    main_checkout = make_repository(tmp_path / "repo")
    a = add_worktree(main_checkout, tmp_path / "lane-a", "feature/a")
    b = add_worktree(main_checkout, tmp_path / "lane-b", "feature/b")
    tls: TlsFiles = make_tls(tmp_path, HOST)
    patch = tmp_path / "resolver"
    patch.mkdir()
    (patch / "sitecustomize.py").write_text(_RESOLVER)
    tokens = TokenRegistry(tmp_path / "data")
    agent = tokens.issue("fixture", "worker:agent")
    (tmp_path / "ledger").mkdir()
    async with open_ledger(tmp_path / "ledger") as ledger:
        await seed(ledger, *two_lanes())
        await seed_pulls(ledger)
        app = build_app(
            ("fixture",),
            (f"{HOST}:*",),
            ledgers={"fixture": ledger},
            authenticate=tokens.authenticate,
        )
        recorder = Recorder(app)
        async with serving_app(recorder, tls=tls) as url:
            env = {"SSL_CERT_FILE": str(tls.root), "PYTHONPATH": str(patch)}
            served = f"https://{HOST}:{urlsplit(url).port}/mcp"
            log = tmp_path / "proxies.log"
            log.touch()
            yield Hosted(served, env, recorder, tokens, agent, main_checkout, a, b, log)


async def close(*sessions: Session) -> None:
    proxies: list[RawProxy] = [session.proxy for session in sessions]
    await asyncio.gather(*(proxy.close() for proxy in proxies))


CLAIM: dict[str, Any] = {"globs": ["docs/**"], "reason": "work"}


async def test_off_by_default_nothing_is_reported_and_a_shared_worker_stays_read_only(
    hosted: Hosted, tmp_path: Path
) -> None:
    bound = hosted.tokens.issue("fixture", "orchestrator", binding=hosted.a)
    plain = await hosted.connect(hosted.a)
    refused = await hosted.connect(hosted.a, token=bound)
    try:
        async with hang_guard():
            await plain.data("snapshot")
            assert "read-only" in await plain.refusal("claim", lane="a", request_id="x", **CLAIM)
            refused.proxy.send(modern("tools/call", 1, {"name": "snapshot", "arguments": {}}))
            message = (await refused.proxy.answer(1))["error"]["message"]
            assert "reported no working directory" in message
    finally:
        await close(plain, refused)
    assert hosted.recorder.seen
    assert hosted.recorder.reports() == []


async def test_two_sessions_bind_over_https_and_no_reported_path_is_logged(
    hosted: Hosted, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)  # the level the daemon logs at; it has no lower setting
    first = await hosted.connect(hosted.a, "--report-checkout")
    second = await hosted.connect(hosted.b, "--report-checkout")
    try:
        async with hang_guard():
            await work_own_lane(first, "a", PULLS)
            await work_own_lane(second, "b", PULLS)
            for session, own, other in ((first, "a", "b"), (second, "b", "a")):
                message = await session.refusal("claim", lane=other, request_id=own, **CLAIM)
                assert f"bound to lane '{own}'" in message
                await session.refusal("pr_ci", pr=PULLS[other][0])
                await session.refusal("ci_log", job=PULLS[other][1])
            # The next request tells a branch switch, and a refusal may name the worktree.
            git(hosted.a, "switch", "--quiet", "-c", "feature/switched")
            assert "'feature/switched'" in (
                await first.refusal("claim", lane="a", request_id="s", **CLAIM)
            )
            git(hosted.a, "switch", "--quiet", "--detach")
            assert str(hosted.a) in await first.refusal("claim", lane="a", request_id="d", **CLAIM)
            await first.select(hosted.b)
            await first.data("claim", lane="b", request_id="selected", **CLAIM)
    finally:
        await close(first, second)
    logged = caplog.text + hosted.log.read_text()
    for private in (str(hosted.a), str(hosted.b), "feature/a", "feature/switched"):
        assert private not in logged
    assert hosted.agent.token_id not in logged


async def test_a_bound_token_works_from_inside_its_binding_only(hosted: Hosted) -> None:
    bound = hosted.tokens.issue("fixture", "orchestrator", binding=hosted.a)
    inside = await hosted.connect(hosted.a, "--report-checkout", token=bound)
    outside = await hosted.connect(hosted.b, "--report-checkout", token=bound)
    try:
        async with hang_guard():
            await inside.data("snapshot")
            outside.proxy.send(modern("tools/call", 1, {"name": "snapshot", "arguments": {}}))
            message = (await outside.proxy.answer(1))["error"]["message"]
            assert str(hosted.a) in message
            assert "outside it" in message
            assert bound.token_id not in message
    finally:
        await close(inside, outside)


async def test_gate_and_watch_pass_the_opt_in_on_for_a_bound_token(hosted: Hosted) -> None:
    bound = hosted.tokens.issue("fixture", "orchestrator", binding=hosted.a)
    gate = ("gate", "5", "--head", PULLS["a"][2], "--token-id", bound.token_id)
    without = await hosted.run(*gate, cwd=hosted.a)
    assert without.returncode == EXIT_FAILURE, without.stderr
    assert hosted.recorder.reports() == []
    inside = await hosted.run(*gate, "--report-checkout", cwd=hosted.a)
    assert inside.returncode == EXIT_REFUSE, inside.stderr
    assert json.loads(inside.stdout)["verdict"] == "REFUSE"
    outside = await hosted.run(*gate, "--report-checkout", cwd=hosted.b)
    assert outside.returncode == EXIT_FAILURE, outside.stderr
    lane = await hosted.connect(hosted.a, "--report-checkout")
    try:
        async with hang_guard():  # something for the orchestrator's watch to wake on
            await lane.data("lane_update", lane="a", waiting_on="orchestrator", request_id="w")
    finally:
        await close(lane)
    watch = ("watch", "--cursor", "0", "--token-id", bound.token_id)
    refused = await hosted.run(*watch, cwd=hosted.a)
    assert refused.returncode == EXIT_FAILURE, refused.stderr
    woken = await hosted.run(*watch, "--report-checkout", cwd=hosted.a)
    assert woken.returncode == 0, woken.stderr
    assert json.loads(woken.stdout)["item"] is not None


async def test_the_shipped_client_never_follows_a_redirect(hosted: Hosted, tmp_path: Path) -> None:
    async def elsewhere(scope: Scope, receive: Receive, send: Send) -> None:
        await Response(status_code=204)(scope, receive, send)

    other = Recorder(elsewhere)
    async with serving_app(other) as target:

        async def redirecting(scope: Scope, receive: Receive, send: Send) -> None:
            await Response(status_code=307, headers={"location": target})(scope, receive, send)

        first = Recorder(redirecting)
        tls = make_tls(tmp_path / "resolver", HOST)
        hosted.env["SSL_CERT_FILE"] = str(tls.root)
        async with serving_app(first, tls=tls) as url:
            named = f"https://{HOST}:{urlsplit(url).port}/mcp"
            session = await hosted.connect(hosted.a, "--report-checkout", url=named)
            try:
                session.proxy.send(modern("tools/call", 1, {"name": "snapshot", "arguments": {}}))
                assert "error" in await session.proxy.answer(1)
            finally:
                await close(session)
    assert first.reports()  # the endpoint the operator named was told
    assert other.seen == []


def test_the_servers_own_symlinks_decide_where_a_reported_path_exists_there_too(
    tmp_path: Path,
) -> None:
    """The documented limit: the server resolves a client's path on its own filesystem."""
    target = tmp_path / "srv"
    target.mkdir()
    (tmp_path / "link").symlink_to(target)
    absent = tmp_path / "client" / "checkout"  # only on the client
    assert within_binding(str(absent), str(absent / "sub"))
    assert not within_binding(str(absent), str(tmp_path / "client" / "checkout-2"))
    (target / "out").symlink_to(tmp_path)
    assert within_binding(str(target), str(tmp_path / "link"))  # a server link leads in
    assert not within_binding(str(target), str(target / "out"))  # and one leads out


async def _sent(
    handler: Any, url: str, worktree: Path, *, report: bool, bearer: str | None = "abc.def"
) -> list[dict[str, Any]]:
    stdout = Output()
    async with client_for(handler) as http:
        proxy = StdioProxy(
            url,
            stdin=lines(modern("tools/call", 1, {"name": "snapshot"})),
            stdout=stdout,
            http=http,
            bearer=bearer,
            directory=str(worktree),
            ancestors=lambda: (),
            report_checkout=report,
        )
        await asyncio.wait_for(proxy.run(), timeout=HANG_GUARD)
    return stdout.messages()


async def test_the_report_is_the_one_a_local_daemon_gets(tmp_path: Path) -> None:
    worktree = add_worktree(make_repository(tmp_path / "r"), tmp_path / "w", "feature/a")
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, content=result_for(json.loads(request.content)))

    await _sent(handler, REMOTE, worktree, report=True)
    await _sent(handler, "http://127.0.0.1:1/mcp", worktree, report=False)
    await _sent(handler, REMOTE, worktree, report=True, bearer=None)
    remote, local, anonymous = (
        {name: value for name, value in request.headers.items() if name.startswith("x-plotroom-")}
        for request in sent
    )
    assert remote == local
    assert anonymous == {}  # as from a local daemon, nothing without a credential
    assert DIRECTORY_HEADER in remote
    assert read_report(Headers(remote)) == SessionCheckout("worktree", str(worktree), "feature/a")


@pytest.mark.parametrize("bearer", ["abc.def", None])
def test_a_plaintext_endpoint_cannot_be_trusted(bearer: str | None) -> None:
    with pytest.raises(EndpointError, match="--report-checkout needs an https URL"):
        StdioProxy(f"http://{HOST}/mcp", bearer=bearer, report_checkout=True)
    StdioProxy("http://127.0.0.1:1/mcp", bearer=bearer, report_checkout=True)


def refusal(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, *args: str, **env: str
) -> str:
    """Why ``connect`` refuses to start. It must fail before it reads stdin."""
    for name in ("PLOTROOM_URL", "PLOTROOM_TOKEN", "PLOTROOM_TOKEN_ID", "PLOTROOM_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert main(["connect", "--stdio", *args]) == EXIT_CONFIG
    return json.loads(capsys.readouterr().err.splitlines()[-1])["reason"]


@pytest.mark.parametrize("empty", [(), ("--url", "")], ids=["no-url", "empty-url"])
def test_an_inherited_url_gets_neither_the_report_nor_a_stored_bearer(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    empty: tuple[str, ...],
) -> None:
    issued = TokenRegistry(tmp_path / "data").issue("demo", "orchestrator")
    reason = refusal(capsys, monkeypatch, "--report-checkout", *empty, PLOTROOM_URL=REMOTE)
    assert "in --url" in reason
    selected = ("--token-id", issued.token_id, *empty)
    assert "both on the command line" in (
        refusal(capsys, monkeypatch, *selected, PLOTROOM_URL=REMOTE)
    )


def test_an_inherited_token_id_is_not_used_with_a_url(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    issued = TokenRegistry(tmp_path / "data").issue("demo", "orchestrator")
    for where in (("--url", REMOTE), ("--url", "http://127.0.0.1:1/mcp")):
        reason = refusal(capsys, monkeypatch, *where, PLOTROOM_TOKEN_ID=issued.token_id)
        assert "both on the command line" in reason
        assert issued.token_id not in reason


def test_one_id_with_two_bearers_is_refused(tmp_path: Path) -> None:
    issued = TokenRegistry(tmp_path / "data").issue("demo", "orchestrator")
    path = local_token_path()
    store = json.loads(path.read_text())
    store["copy"] = {issued.token_id: issued.bearer}
    path.write_text(json.dumps(store))
    assert select_token_by_id(issued.token_id, REMOTE) == issued.bearer
    store["copy"] = {issued.token_id: f"{issued.token_id}.{'A' * 43}"}
    path.write_text(json.dumps(store))
    with pytest.raises(TokenError, match="several local tokens") as raised:
        select_token_by_id(issued.token_id, REMOTE)
    assert issued.token_id not in str(raised.value)


def test_a_stored_bearer_for_a_url_is_selected_by_id_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    issued = TokenRegistry(tmp_path / "data").issue("demo", "orchestrator")
    TokenRegistry(tmp_path / "other").issue("demo", "clerk")
    assert select_token_by_id(issued.token_id, REMOTE) == issued.bearer
    with pytest.raises(TokenError, match="no local token"):
        select_token_by_id("0" * 24, REMOTE)

    absent = "f" * 24
    reason = refusal(capsys, monkeypatch, "--url", f"{REMOTE}?key=hidden", "--token-id", absent)
    assert REMOTE in reason
    assert "hidden" not in reason
    assert absent not in reason
    both = ("--url", REMOTE, "--token-id", issued.token_id)
    assert "two credentials" in refusal(capsys, monkeypatch, *both, PLOTROOM_TOKEN=issued.bearer)
    plaintext = ("--url", f"http://{HOST}/mcp", "--token-id", issued.token_id)
    assert "plaintext" in refusal(capsys, monkeypatch, *plaintext)
    reporting = refusal(capsys, monkeypatch, "--url", f"http://{HOST}/mcp", "--report-checkout")
    assert "https" in reporting


async def test_an_untrusted_certificate_is_refused_before_anything_is_sent(hosted: Hosted) -> None:
    del hosted.env["SSL_CERT_FILE"]
    session = await hosted.connect(hosted.a, "--report-checkout")
    try:
        session.proxy.send(modern("tools/call", 1, {"name": "snapshot", "arguments": {}}))
        message = (await session.proxy.answer(1))["error"]["message"]
    finally:
        await close(session)
    assert "TLS certificate verification failed" in message
    assert hosted.recorder.seen == []
