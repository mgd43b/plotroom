"""Bounded, repository-scoped GitHub reads shared by the detail fetchers."""

import json
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, nullcontext
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from urllib.parse import unquote

import httpx

from plotroom.adapters.github import (
    API_VERSION,
    MERGE_COMMIT_API_VERSION,
    GitHubHTTPError,
    GitHubRateLimited,
    GitHubRefused,
    GitHubServerError,
    GitHubUnavailable,
    check_read_base,
    is_rate_limited,
)
from plotroom.adapters.github.budget import RateBudget
from plotroom.adapters.github.enterprise import SCALE_PULLS, GitHubEnterprise, rest_operation
from plotroom.core.events import format_time
from plotroom.core.github import MergeRecord, PullRequest, valid_git_sha

type Row = dict[str, Any]
MAX_PAGES = 30
MAX_RESPONSE = 8 * 1024 * 1024


class GitHubShapeError(ValueError):
    """A reply that is not the shape Plotroom reads.

    Raised only with a fixed message of Plotroom's own, never with reply text, so a failed read
    may log it.
    """


class GitHubReplyError(GitHubUnavailable):
    """A reply GitHub served that cannot be read as a whole, such as a broken page sequence.

    Raised only with a fixed message of Plotroom's own, never with reply text, so a failed read
    may log it.
    """


class SummaryFieldError(GitHubReplyError):
    """The scale response has no usable repository or field error scope."""


class GitHubPagesShifted(GitHubReplyError):
    """A page read earlier changed before the listing finished: items moved between pages."""

    def __init__(self) -> None:
        super().__init__("GitHub pages shifted during the read")


def obj(value: Any) -> Row:
    if not isinstance(value, dict):
        raise GitHubShapeError("expected an object")
    return cast("Row", value)


def _array(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise GitHubShapeError("expected a list")
    return cast("list[Any]", value)


def rows(value: Any) -> list[Row]:
    return [obj(row) for row in _array(value)]


def string(value: Any) -> str:
    if not isinstance(value, str):
        raise GitHubShapeError("expected a string")
    return value


def number(value: Any) -> int:
    if type(value) is not int or not 0 < value <= 2**63 - 1:
        raise GitHubShapeError("expected a positive integer")
    return value


def _merged_at(value: Any) -> bool:
    return datetime.fromisoformat(string(value)).utcoffset() is not None


def _login(value: Any) -> str | None:
    """The login of a GraphQL actor, or None when GitHub returns no actor (a deleted account)."""
    if value is None:
        return None
    login = obj(value)["login"]
    return string(login) if isinstance(login, str) and login else None


AUTO_MERGE_ENABLED_EVENTS = frozenset(
    {"AutoMergeEnabledEvent", "AutoRebaseEnabledEvent", "AutoSquashEnabledEvent"}
)


def _auto_merge(timeline: Row) -> tuple[bool, str | None, str | None]:
    """Whether auto-merge was armed when the pull request merged, by whom and when.

    The last enable or disable event decides: enabled, for any merge method, means armed. A
    pull request that never had auto-merge has no events and was not armed.
    """
    nodes = rows(timeline["nodes"])
    if not nodes or nodes[-1]["__typename"] not in AUTO_MERGE_ENABLED_EVENTS:
        return False, None, None
    event = nodes[-1]
    return (
        True,
        _login(event["actor"]),
        format_time(datetime.fromisoformat(string(event["createdAt"]))),
    )


def _merge_oid(value: Any) -> str | None:
    if value is None:
        return None
    oid = string(value)
    if not valid_git_sha(oid):
        raise GitHubShapeError("invalid merge OID")
    return oid


class GitHubNotFound(GitHubHTTPError):
    """A configured GitHub read endpoint did not return its resource."""

    def __init__(self, endpoint: str) -> None:
        super().__init__(404, endpoint, "GitHub resource is unavailable")


@dataclass(frozen=True)
class ReviewThreadPull:
    node_id: str
    author_login: str


@dataclass(frozen=True)
class _ObservedPage:
    records: list[Any]
    more: bool
    etag: str | None
    last_page: int | None
    has_next: bool


def _authorization_failure(error: Row) -> bool:
    """A GraphQL error that says the credential lacks access, not that the PR is unreadable."""
    message = error.get("message")
    return error.get("type") in ("FORBIDDEN", "UNAUTHORIZED") or (
        isinstance(message, str)
        and any(
            phrase in message.lower()
            for phrase in ("resource not accessible", "not accessible by", "forbidden")
        )
    )


def _check_thread_fields(connection: Row, cadence: bool) -> None:
    """Check the nested selection before a consumer can use a partial page."""
    page = obj(connection["pageInfo"])
    if type(connection["totalCount"]) is not int or type(page["hasNextPage"]) is not bool:
        raise GitHubShapeError("missing review thread pagination")
    if page["hasNextPage"]:
        string(page["endCursor"])
    for thread in rows(connection["nodes"]):
        string(thread["id"])
        if type(thread["isResolved"]) is not bool:
            raise GitHubShapeError("missing review thread resolution")
        if not cadence:
            string(thread["path"])
            if thread["line"] is not None:
                number(thread["line"])
            continue
        comments = obj(thread["comments"])
        if (
            type(comments["totalCount"]) is not int
            or type(obj(comments["pageInfo"])["hasNextPage"]) is not bool
        ):
            raise GitHubShapeError("missing review comment pagination")
        for comment in rows(comments["nodes"]):
            string(comment["id"])
            string(comment["authorAssociation"])
            # Deleted accounts yield null. An omitted author field is still incomplete.
            if comment["author"] is not None:
                actor = obj(comment["author"])
                string(actor["login"])
                string(actor["__typename"])
            if comment["replyTo"] is not None:
                string(obj(comment["replyTo"])["id"])


class GitHubReadClient:
    def __init__(
        self,
        api_url: str,
        repository: str,
        budget: RateBudget | None = None,
        *,
        enterprise: GitHubEnterprise | None = None,
    ) -> None:
        self.capabilities = enterprise
        check_read_base(api_url, enterprise)
        self.graphql_url = enterprise.graphql if enterprise else f"{api_url}/graphql"
        self.api_url = api_url
        self.repository = repository
        self.budget = budget
        self.requests = 0  # every request answered, for a pass that bounds what it starts
        self.endpoint = f"{api_url}/repos/{repository}"

    def _measured_query(self, query: str) -> str:
        if self.budget is not None and self.budget.scale_mode:
            return query.replace("{\n", "{\n  rateLimit { cost }\n", 1)
        return query

    async def _read(
        self,
        client: httpx.AsyncClient,
        token: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        query: Row | None = None,
        etag: str | None = None,
        artifact_redirect: bool = False,
        api_version: str = API_VERSION,
        operation: str = "",
    ) -> tuple[Any, httpx.Response]:
        scope = ""
        if self.capabilities:
            if query is not None:
                scope = str(query["variables"].get("number", ""))
                if url != self.graphql_url:
                    raise GitHubUnavailable("Untrusted GitHub GraphQL destination")
            else:
                # Check before HTTPX or a proxy normalizes dot segments into a web path.
                path = url.removeprefix(self.endpoint)
                if (
                    path == url
                    or (path and not path.startswith("/"))
                    or ".." in unquote(path).replace("\\", "/").split("/")
                ):
                    raise GitHubUnavailable("Untrusted GitHub REST destination")
                operation = rest_operation(path)
                scope = path
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": api_version,
        }
        if etag is not None:
            headers["If-None-Match"] = etag
        budget = self.budget
        # All readers of the same project see the preceding REST response's balance
        # before they ask for admission. Streaming the bounded body needs no lock.
        async with AsyncExitStack() as stack:
            lock = (
                budget.rest_lock
                if budget and budget.scale_mode and query is None
                else nullcontext()
            )
            async with lock:
                if budget and budget.unguarded_stop():
                    raise GitHubUnavailable("GitHub rate floor reached")
                spend = budget.start(graphql=query is not None) if budget else None
                response = await stack.enter_async_context(
                    client.stream(
                        "GET" if query is None else "POST",
                        url,
                        params=params,
                        json=query,
                        headers=headers,
                        follow_redirects=False,
                    )
                )
                self.requests += 1
                if budget:
                    budget.observe(response, spend, graphql=query is not None)
            if self.capabilities:
                self.capabilities.observe(
                    operation, response, graphql=query is not None, scope=scope
                )
            if (response.status_code == 304 and etag is not None) or (
                response.status_code == 302 and artifact_redirect
            ):
                return None, response
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > MAX_RESPONSE:
                    raise GitHubReplyError("GitHub response exceeded the byte limit")
            if response.status_code == 429 or (
                response.status_code == 403
                and (
                    is_rate_limited(
                        httpx.Response(403, headers=response.headers, content=bytes(body))
                    )
                )
            ):
                if self.capabilities:
                    self.capabilities.failure(operation, "rate limit", scope)
                raise GitHubRateLimited(response.headers)
            if response.status_code != 200:
                path = httpx.URL(url).path
                if response.status_code == 404:
                    raise GitHubNotFound(path)
                if response.status_code in (401, 403):
                    raise GitHubRefused(response.status_code, path)
                if response.status_code >= 500:
                    raise GitHubServerError(response.status_code, path)
                raise GitHubHTTPError(response.status_code, path)
            try:
                result = json.loads(body)
                if query is not None and spend is not None:
                    spend.graphql_cost(result)
                if self.capabilities and query is not None:
                    self._graphql_capabilities(operation, result, response, scope)
                return result, response
            except ValueError as exc:
                if operation == SCALE_PULLS and isinstance(exc, GitHubShapeError):
                    raise SummaryFieldError("GitHub pull summaries unavailable") from None
                raise GitHubReplyError("GitHub returned invalid JSON") from None

    def _graphql_capabilities(
        self, operation: str, result: Any, response: httpx.Response, scope: str
    ) -> None:
        assert self.capabilities
        document = obj(result)
        if document.get("errors"):
            errors = rows(document["errors"])
            if response.headers.get("X-RateLimit-Remaining") == "0" or any(
                error.get("type") == "RATE_LIMITED"
                or "rate limit" in str(error.get("message", "")).lower()
                for error in errors
            ):
                self.capabilities.failure(operation, "rate limit", scope)
                raise GitHubRateLimited(response.headers)
            if any(_authorization_failure(error) for error in errors):
                self.capabilities.failure(operation, "authentication", scope)
                raise GitHubRefused(403, "/api/graphql")
            if operation == SCALE_PULLS:
                return  # pull_summaries scopes field errors to the affected aliases
            self.capabilities.failure(operation, "GraphQL field unavailable", scope)
            raise GitHubReplyError(f"{operation} field unavailable")
        if operation == SCALE_PULLS:
            return  # pull_summaries validates the batch before individual summaries
        try:
            repository = obj(obj(document["data"])["repository"])
            pull = obj(repository["pullRequest"])
            if operation == "GraphQL merge record":
                if not {"mergeCommit", "mergedBy", "autoMergeTimeline"} <= pull.keys():
                    raise KeyError
            else:
                cadence = operation == "GraphQL cadence threads"
                if cadence:
                    string(repository["nameWithOwner"])
                    string(pull["id"])
                    number(pull["number"])
                    if pull["author"] is not None:
                        string(obj(pull["author"])["login"])
                string(pull["headRefOid"])
                _check_thread_fields(obj(pull["reviewThreads"]), cadence)
        except KeyError, GitHubShapeError:
            self.capabilities.failure(operation, "GraphQL field unavailable", scope)
            raise GitHubReplyError(f"{operation} field unavailable") from None

    async def get(
        self,
        client: httpx.AsyncClient,
        token: str,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        api_version: str = API_VERSION,
    ) -> Row | list[Any]:
        value, _ = await self._read(
            client, token, self.endpoint + path, params=params, api_version=api_version
        )
        if isinstance(value, list):
            return cast("list[Any]", value)
        return obj(value)

    async def artifact_location(self, client: httpx.AsyncClient, token: str, artifact: int) -> str:
        """Read a signed artifact location without following it with API credentials."""
        return await self._redirect_location(
            client, token, f"/actions/artifacts/{number(artifact)}/zip", "artifact"
        )

    async def job_log_location(self, client: httpx.AsyncClient, token: str, job: int) -> str:
        """Read a signed job log location without following it with API credentials."""
        return await self._redirect_location(
            client, token, f"/actions/jobs/{number(job)}/logs", "job log"
        )

    async def _redirect_location(
        self, client: httpx.AsyncClient, token: str, path: str, what: str
    ) -> str:
        _, response = await self._read(
            client, token, f"{self.endpoint}{path}", artifact_redirect=True
        )
        locations = response.headers.get_list("location")
        if response.status_code != 302 or len(locations) != 1:
            raise GitHubUnavailable(f"GitHub did not return one {what} download location")
        return locations[0]

    async def page(
        self,
        client: httpx.AsyncClient,
        token: str,
        path: str,
        page: int,
        *,
        params: Mapping[str, Any] | None = None,
        key: str | None = None,
        verify_total: bool = False,
        verify_terminal: bool = False,
    ) -> tuple[list[Row], bool]:
        records, more = await self.raw_page(
            client,
            token,
            path,
            page,
            params=params,
            key=key,
            verify_total=verify_total,
            verify_terminal=verify_terminal,
        )
        return rows(records), more

    async def raw_page(
        self,
        client: httpx.AsyncClient,
        token: str,
        path: str,
        page: int,
        *,
        params: Mapping[str, Any] | None = None,
        key: str | None = None,
        verify_total: bool = False,
        verify_terminal: bool = False,
    ) -> tuple[list[Any], bool]:
        """Read a validated page with its members available for individual decoding."""
        result = await self._observe_page(
            client,
            token,
            path,
            page,
            params=params,
            key=key,
            verify_total=verify_total,
            verify_terminal=verify_terminal,
        )
        assert result is not None
        return result.records, result.more

    async def _observe_page(
        self,
        client: httpx.AsyncClient,
        token: str,
        path: str,
        page: int,
        *,
        params: Mapping[str, Any] | None,
        key: str | None,
        verify_total: bool,
        verify_terminal: bool,
        etag: str | None = None,
    ) -> _ObservedPage | None:
        value, response = await self._read(
            client,
            token,
            self.endpoint + path,
            params={**(params or {}), "per_page": 100, "page": page},
            etag=etag,
        )
        if response.status_code == 304:
            return None
        current_etag = response.headers.get("ETag")
        records = _array(obj(value)[key] if key is not None else value)
        if len(records) > 100:
            raise GitHubReplyError("GitHub returned an oversized page")
        link = response.links.get("next")
        if verify_total:
            total = obj(value).get("total_count")
            covered = (page - 1) * 100 + len(records)
            if type(total) is not int or not (
                total == covered if link is None else len(records) == 100 and total > covered
            ):
                raise GitHubReplyError("GitHub returned an incomplete result count")
        last = response.links.get("last") if verify_terminal else None
        last_page = None
        if last is not None:
            try:
                last_page = int(httpx.URL(last["url"]).params["page"])
            except KeyError, ValueError, httpx.InvalidURL:
                raise GitHubReplyError("GitHub returned invalid pagination") from None
            valid_last = last_page == page if link is None else last_page > page
            if not valid_last:
                raise GitHubReplyError("GitHub returned incomplete pagination")
        if link is None:
            # Array endpoints cannot give a total. A full page might be the
            # last one, so probe by number instead of trusting an absent Link.
            return _ObservedPage(
                records, verify_terminal and len(records) == 100, current_etag, last_page, False
            )
        try:
            next_page = int(httpx.URL(link["url"]).params["page"])
        except KeyError, ValueError, httpx.InvalidURL:
            raise GitHubReplyError("GitHub returned invalid pagination") from None
        if next_page != page + 1:
            raise GitHubReplyError("GitHub returned invalid pagination")
        return _ObservedPage(records, True, current_etag, last_page, True)

    async def pages(
        self,
        client: httpx.AsyncClient,
        token: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        key: str | None = None,
        recent: bool = False,
        verify_total: bool = False,
        verify_terminal: bool = False,
        verify_boundaries: bool = False,
        max_pages: int = MAX_PAGES,
        require_full_pages: bool = False,
    ) -> AsyncIterator[Row]:
        async def read(index: int, etag: str | None = None) -> _ObservedPage | None:
            return await self._observe_page(
                client,
                token,
                path,
                index,
                params=params,
                key=key,
                verify_total=verify_total,
                verify_terminal=verify_terminal,
                etag=etag,
            )

        prior = None
        advertised_last = None
        expected_nonempty = False
        for page in range(1, max_pages + 1 + verify_terminal):
            observed = await read(page)
            assert observed is not None
            records, more = observed.records, observed.more
            if page > max_pages and (records or more):
                break
            if require_full_pages:
                if expected_nonempty and not records:
                    raise GitHubReplyError("GitHub returned an empty advertised page")
                expected_nonempty = observed.has_next
                if more and len(records) != 100:
                    raise GitHubReplyError("GitHub returned a short nonterminal page")
                if observed.last_page is not None:
                    if observed.last_page > max_pages:
                        raise GitHubReplyError("GitHub read exceeded the page limit")
                    if advertised_last not in (None, observed.last_page):
                        raise GitHubReplyError("GitHub returned conflicting last pages")
                    advertised_last = observed.last_page
                if advertised_last is not None and (
                    (page < advertised_last and not more)
                    or (
                        page == advertised_last
                        and (observed.has_next or (page > 1 and not records))
                    )
                    or (page > advertised_last and (records or more))
                ):
                    raise GitHubReplyError("GitHub returned incomplete pagination")
            if verify_boundaries and prior is not None:
                confirmed = await read(page - 1, prior.etag)
                if confirmed is not None and (
                    (confirmed.records, confirmed.more) != (prior.records, prior.more)
                    or (
                        require_full_pages
                        and (confirmed.last_page, confirmed.has_next)
                        != (prior.last_page, prior.has_next)
                    )
                ):
                    raise GitHubPagesShifted
            for row in rows(records):
                yield row
            if recent or not more:
                return
            prior = observed if verify_boundaries else None
        raise GitHubReplyError("GitHub read exceeded the page limit")

    async def pull_merge_record(
        self, client: httpx.AsyncClient, token: str, pull: PullRequest
    ) -> MergeRecord | None:
        """Read one merged pull request's merge commit, time, merger and auto-merge history."""
        repository = self.repository.lower()
        if pull.repository.lower() != repository or not valid_git_sha(pull.head_sha):
            return None
        owner, name = self.repository.split("/")
        result, response = await self._read(
            client,
            token,
            self.graphql_url,
            operation="GraphQL merge record",
            query={
                "query": self._measured_query(PULL_MERGE_SHA_QUERY),
                "variables": {"owner": owner, "name": name, "number": number(pull.number)},
            },
        )
        document = obj(result)
        if "errors" in document and (errors := rows(document["errors"])):
            if response.headers.get("X-RateLimit-Remaining") == "0" or any(
                error.get("type") == "RATE_LIMITED"
                or (
                    isinstance(message := error.get("message"), str)
                    and "rate limit" in message.lower()
                )
                for error in errors
            ):
                raise GitHubRateLimited(response.headers)
            if any(_authorization_failure(error) for error in errors):
                raise GitHubRefused(403, "/graphql")
            return None
        base = obj(obj(document["data"])["repository"])
        current = obj(base["pullRequest"])
        if (
            string(base["nameWithOwner"]).lower() != repository
            or string(obj(current["repository"])["nameWithOwner"]).lower() != repository
            or number(current["number"]) != pull.number
            or current["merged"] is not True
            or current["state"] != "MERGED"
            or not _merged_at(current["mergedAt"])
            or string(current["headRefOid"]) != pull.head_sha
        ):
            return None
        merged_at = format_time(datetime.fromisoformat(string(current["mergedAt"])))
        merged_by = _login(current["mergedBy"])
        armed, armed_by, armed_at = _auto_merge(obj(current["autoMergeTimeline"]))
        commit = current["mergeCommit"]
        if commit is not None:
            oid = _merge_oid(string(obj(commit)["oid"]))
            return MergeRecord(oid, merged_at, merged_by, armed, armed_by, armed_at)

        # Version 2026-03-10 removed ``merge_commit_sha`` from every pull request payload.
        detail = obj(
            await self.get(
                client, token, f"/pulls/{pull.number}", api_version=MERGE_COMMIT_API_VERSION
            )
        )
        if (
            number(detail["number"]) != pull.number
            or detail["merged"] is not True
            or detail["state"] != "closed"
            or not _merged_at(detail["merged_at"])
            or string(obj(obj(detail["base"])["repo"])["full_name"]).lower() != repository
            or string(obj(detail["head"])["sha"]) != pull.head_sha
        ):
            return None
        oid = _merge_oid(detail["merge_commit_sha"])
        return MergeRecord(oid, merged_at, merged_by, armed, armed_by, armed_at)

    async def pull_summaries(
        self,
        client: httpx.AsyncClient,
        token: str,
        numbers: tuple[int, ...],
        *,
        kodus: bool = False,
    ) -> Row:
        """Read a bounded set of explicitly named PRs without relying on list ordering."""
        owner, name = self.repository.split("/")
        aliases = " ".join(f"p{n}: pullRequest(number: {n}) {{ ...ScalePull }}" for n in numbers)
        result, response = await self._read(
            client,
            token,
            self.graphql_url,
            operation=SCALE_PULLS,
            query={
                "query": SCALE_QUERY.replace("PULLS", aliases).replace(
                    "# KODUS", KODUS_MATCHES if kodus else ""
                ),
                "variables": {"owner": owner, "name": name},
            },
        )
        document = obj(result)
        failed: set[str] = set()
        errors = rows(document.get("errors", []))
        if errors and (
            response.headers.get("X-RateLimit-Remaining") == "0"
            or any(
                error.get("type") == "RATE_LIMITED"
                or "rate limit" in str(error.get("message", "")).lower()
                for error in errors
            )
        ):
            raise GitHubRateLimited(response.headers)
        aliases = {f"p{n}" for n in numbers}
        try:
            for error in errors:
                match error.get("path"):
                    case ["repository", str(alias), *_] if alias in aliases:
                        failed.add(alias)
                    case _:
                        raise GitHubShapeError("unscoped field error")
            repository = obj(obj(document["data"])["repository"])
            actual = string(repository["nameWithOwner"])
        except KeyError, GitHubShapeError:
            raise SummaryFieldError("GitHub pull summaries unavailable") from None
        if actual.lower() != self.repository.lower():
            raise GitHubReplyError("GitHub returned a different repository")
        return {key: value for key, value in repository.items() if key not in failed}

    async def review_threads(
        self,
        client: httpx.AsyncClient,
        token: str,
        pull: int,
        head_sha: str,
        *,
        cadence: ReviewThreadPull | None = None,
    ) -> AsyncIterator[Row]:
        owner, name = self.repository.split("/")
        cursor: str | None = None
        cursors: set[str] = set()
        identifiers: set[str] = set()
        expected: int | None = None
        for _ in range(MAX_PAGES):
            result, response = await self._read(
                client,
                token,
                self.graphql_url,
                operation="GraphQL review threads"
                if cadence is None
                else "GraphQL cadence threads",
                query={
                    "query": self._measured_query(
                        REVIEW_THREADS_QUERY if cadence is None else CADENCE_THREADS_QUERY
                    ),
                    "variables": {"owner": owner, "name": name, "number": pull, "after": cursor},
                },
            )
            document = obj(result)
            if document.get("errors"):
                errors = rows(document["errors"])
                if any(error.get("type") == "RATE_LIMITED" for error in errors):
                    raise GitHubRateLimited(response.headers)
                raise GitHubReplyError("GitHub review thread query failed")
            repository = obj(obj(document["data"])["repository"])
            current = obj(repository["pullRequest"])
            if cadence is not None and current["author"] is None:
                raise GitHubReplyError("Cannot verify the cadence pull request author")
            if cadence is not None and (
                string(repository["nameWithOwner"]).lower() != self.repository.lower()
                or number(current["number"]) != pull
                or current["id"] != cadence.node_id
                or string(obj(current["author"])["login"]).lower() != cadence.author_login
            ):
                raise GitHubReplyError("GitHub returned threads for a different pull request")
            if string(current["headRefOid"]) != head_sha:
                raise GitHubReplyError("PR head moved during review thread poll")
            connection = obj(current["reviewThreads"])
            total = connection["totalCount"]
            if type(total) is not int or total < 0 or (expected is not None and total != expected):
                raise GitHubReplyError("GitHub returned an inconsistent review thread count")
            expected = total
            nodes = rows(connection["nodes"])
            if len(nodes) > 100:
                raise GitHubReplyError("GitHub returned an oversized review thread page")
            for row in nodes:
                identifier = string(row["id"])
                if not identifier or identifier in identifiers:
                    raise GitHubReplyError("GitHub returned an invalid review thread ID")
                identifiers.add(identifier)
                yield row
            page = obj(connection["pageInfo"])
            more = page["hasNextPage"]
            if more is False and len(identifiers) == expected:
                return
            if more is not True or not nodes or len(identifiers) >= expected:
                raise GitHubReplyError("GitHub returned an incomplete review thread list")
            cursor = string(page["endCursor"])
            if not cursor or cursor in cursors:
                raise GitHubReplyError("GitHub returned invalid review thread pagination")
            cursors.add(cursor)
        raise GitHubReplyError("GitHub review threads exceeded the page limit")


PULL_MERGE_SHA_QUERY = """
query PullMergeSha($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    nameWithOwner
    pullRequest(number: $number) {
      repository { nameWithOwner }
      number
      merged
      state
      mergedAt
      headRefOid
      mergeCommit { oid }
      mergedBy { login }
      autoMergeTimeline: timelineItems(
        last: 10
        itemTypes: [
          AUTO_MERGE_ENABLED_EVENT
          AUTO_REBASE_ENABLED_EVENT
          AUTO_SQUASH_ENABLED_EVENT
          AUTO_MERGE_DISABLED_EVENT
        ]
      ) {
        nodes {
          __typename
          ... on AutoMergeEnabledEvent { createdAt actor { login } }
          ... on AutoRebaseEnabledEvent { createdAt actor { login } }
          ... on AutoSquashEnabledEvent { createdAt actor { login } }
          ... on AutoMergeDisabledEvent { createdAt actor { login } }
        }
      }
    }
  }
}
"""


REVIEW_THREADS_QUERY = """
query PullReviewThreads($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      headRefOid
      reviewThreads(first: 100, after: $after) {
        totalCount
        nodes { id isResolved path line }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}
"""


CADENCE_THREADS_QUERY = """
query PullCadenceThreads($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    nameWithOwner
    pullRequest(number: $number) {
      id
      number
      author { login }
      headRefOid
      reviewThreads(first: 100, after: $after) {
        totalCount
        nodes {
          id
          isResolved
          comments(first: 100) {
            totalCount
            nodes { id author { __typename login } authorAssociation replyTo { id } }
            pageInfo { hasNextPage }
          }
        }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}
"""


SCALE_QUERY = """
query ScalePulls($owner: String!, $name: String!) {
  rateLimit { cost }
  repository(owner: $owner, name: $name) { nameWithOwner PULLS }
}
fragment ScalePull on PullRequest {
  number state isDraft updatedAt body
  headRefName headRefOid headRepository { nameWithOwner } baseRefName baseRefOid
  labels(first: 100) { totalCount pageInfo { hasNextPage } nodes { id name } }
  timelineItems(first: 100, itemTypes: [LABELED_EVENT, UNLABELED_EVENT]) {
    totalCount pageInfo { hasNextPage }
    nodes {
      __typename
      ... on LabeledEvent { id actor { __typename login } label { name } }
      ... on UnlabeledEvent { id actor { __typename login } label { name } }
    }
  }
  reviews(first: 100) {
    totalCount pageInfo { hasNextPage }
    nodes { id state updatedAt author { __typename login } submittedAt commit { oid } }
  }
  reviewThreads(first: 100) {
    totalCount pageInfo { hasNextPage } nodes { id isResolved path line }
  }
  commits(last: 1) {
    nodes {
      commit {
        oid
        status { contexts { id context state creator {
          ... on User { databaseId } ... on Bot { databaseId }
        } createdAt } }
        checkSuites(first: 10) {
          totalCount pageInfo { hasNextPage }
          nodes {
            id app { databaseId slug }
            # KODUS
            checkRuns(first: 100, filterBy: {checkType: ALL}) {
              totalCount pageInfo { hasNextPage }
              nodes { id name status conclusion startedAt completedAt summary }
            }
          }
        }
      }
    }
  }
}
"""


KODUS_MATCHES = """
matchingPullRequests(first: 10) {
  totalCount pageInfo { hasNextPage }
  nodes { id number headRefOid databaseId repository { databaseId } headRepository { databaseId } }
}
"""
