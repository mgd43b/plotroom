"""One trusted GitHub Enterprise Server and its process-local observations."""

import re
from collections import OrderedDict
from datetime import date
from ipaddress import IPv6Address
from typing import Any

import httpx

from plotroom.adapters.github import GitHubUnavailable

SCALE_PULLS = "GraphQL scale pulls"
_MAX_FAILURES = 512
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _version_date(value: str) -> bool:
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def enterprise_origin(value: object) -> str:
    """Accept only an unambiguous HTTPS authority. Store default ports consistently."""
    if isinstance(value, str) and (
        match := re.fullmatch(
            r"https://([A-Za-z0-9.-]+|\[[a-fA-F0-9:.]+\])(?::([0-9]{1,5}))?/?", value
        )
    ):
        host = match[1].lower()
        port = int(match[2] or "443")
        if host.startswith("["):
            host = f"[{IPv6Address(host[1:-1])}]"
        elif len(host) > 253 or not all(_LABEL.fullmatch(part) for part in host.split(".")):
            raise ValueError("invalid GitHub Enterprise Server hostname")
        if host in {"github.com", "api.github.com"}:
            raise ValueError("the public GitHub service is not a GHES origin")
        if 1 <= port <= 65535:
            origin = f"https://{host}" + (f":{port}" if port != 443 else "")
            try:
                httpx.URL(origin)
            except httpx.InvalidURL:
                raise ValueError("invalid GitHub Enterprise Server origin") from None
            return origin
    raise ValueError("expected one HTTPS GitHub Enterprise Server origin")


class GitHubEnterprise:
    """Destinations and bounded diagnostics shared only by one project's GitHub readers."""

    def __init__(self, origin: str) -> None:
        self.origin = enterprise_origin(origin)
        self.rest = self.origin + "/api/v3"
        self.graphql = self.origin + "/api/graphql"
        self._version = "unknown"
        self._rest_version = "unknown"
        # Recovery is resource-specific. The snapshot exposes only fixed operation names.
        self._failures: OrderedDict[tuple[str, str], str] = OrderedDict()

        # Bounded by open PRs, independent of churn in the resource cache.
        self.failed_summaries: set[int] = set()

    def check_base(self, api_url: str) -> None:
        if api_url != self.rest:
            raise ValueError("GitHub API does not match the trusted GHES origin")

    def report(self) -> dict[str, Any]:
        failures = {name: reason for (name, _), reason in self._failures.items()}
        if self.failed_summaries:
            field = "GraphQL field unavailable"
            transport = failures.get(SCALE_PULLS)
            failures[SCALE_PULLS] = f"{transport}, {field}" if transport else field
        return {
            "host": self.origin.removeprefix("https://"),
            "enterprise_version": self._version,
            "rest_version": self._rest_version,
            "failures": failures,
        }

    def failure(self, operation: str, reason: str, scope: str = "") -> None:
        # Some failed reads (old heads, expired logs) will never be repeated.
        key = operation, scope
        self._failures[key] = reason
        self._failures.move_to_end(key)
        if len(self._failures) > _MAX_FAILURES:
            self._failures.popitem(last=False)

    def observe(
        self, operation: str, response: httpx.Response, *, graphql: bool = False, scope: str = ""
    ) -> None:
        # Never expose provider messages, arbitrary path components, or unvalidated headers.
        version = response.headers.get("X-GitHub-Enterprise-Version", "")
        selected = response.headers.get("X-GitHub-Api-Version-Selected", "")
        if re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", version):
            self._version = version
        valid_version = _version_date(selected)
        if not graphql and valid_version:
            self._rest_version = selected
        status = response.status_code
        if status == 429 or (
            status == 403
            and (
                response.headers.get("X-RateLimit-Remaining") == "0"
                or "Retry-After" in response.headers
            )
        ):
            self.failure(operation, "rate limit", scope)
        elif status in (401, 403):
            self.failure(operation, "authentication", scope)
        elif not graphql and status in (400, 410):
            # Neither status alone proves a version mismatch.
            try:
                requested = response.request.headers.get("X-GitHub-Api-Version")
            except RuntimeError:  # A standalone response has no request to compare.
                requested = None
            mismatch = valid_version and requested and selected != requested
            self.failure(
                operation, "unsupported API version" if mismatch else f"HTTP {status}", scope
            )
        elif status in (404, 405, 410, 501):
            self.failure(operation, "endpoint unavailable", scope)
        elif (
            status >= 300
            and status != 304
            and not (status == 302 and operation in {"logs", "actions/artifacts"})
        ):
            self.failure(operation, f"HTTP {status}", scope)
        else:
            self._failures.pop((operation, scope), None)
            # A conditional pull page may still carry fresh pagination headers.
            if graphql or (
                status not in (200, 201) and not (status == 304 and operation == "pull list")
            ):
                return
            if selected and selected != response.request.headers["X-GitHub-Api-Version"]:
                if not valid_version:
                    self.failure(operation, "invalid API version header", scope)
                    raise GitHubUnavailable("GitHub returned an invalid API version header")
                self.failure(operation, "unsupported API version", scope)
                raise GitHubUnavailable("GitHub selected an unsupported API version")
            # Only the page number is ever used. Refuse foreign links even when a
            # caller could construct the next request safely from its own endpoint.
            for link in response.links.values():
                url = link.get("url", "")
                if not url.startswith(self.rest + "/") or "#" in url or "\\" in url:
                    self.failure(operation, "unsafe pagination", scope)
                    raise GitHubUnavailable("GitHub returned unsafe pagination")

    def run_url(self, repository: str, value: object) -> str | None:
        """Retain only an Actions run or job on this repository's web origin."""
        if isinstance(value, str) and (
            match := re.fullmatch(
                r"https://[^/]+/[^/]+/[^/]+(/actions/runs/[0-9]{1,18}(?:/job/[0-9]{1,18})?)", value
            )
        ):
            canonical = f"{self.origin}/{repository}{match[1]}"
            if value.lower() == canonical.lower():
                return canonical
        return None


def rest_operation(path: str) -> str:
    """Describe routes by fixed names, excluding IDs, branches and other provider input."""
    if path.endswith("/statuses"):
        return "deployment statuses" if path.startswith("/deployments/") else "commit statuses"
    for name in (
        "check-runs",
        "annotations",
        "labels",
        "events",
        "reviews",
        "comments",
        "commits",
        "files",
        "blocked_by",
        "sub_issues",
        "jobs",
        "logs",
        "artifacts",
    ):
        if path.endswith("/" + name):
            return name
    for name in (
        "actions/runs",
        "actions/workflows",
        "actions/jobs",
        "actions/artifacts",
        "git/trees",
        "git/blobs",
        "pulls",
        "issues",
        "milestones",
        "branches",
        "deployments",
        "compare",
    ):
        if path == "/" + name or path.startswith("/" + name + "/"):
            return name
    return "repository"
