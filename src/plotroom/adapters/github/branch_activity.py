"""Read the mapped branch and its open pull requests independently of webhook deliveries."""

from urllib.parse import quote

import httpx

from plotroom.adapters.github import GitHubUnavailable
from plotroom.adapters.github.read import (
    GitHubReadClient,
    GitHubReplyError,
    GitHubShapeError,
    number,
    obj,
    string,
)
from plotroom.core.claim_activity import BranchObservation
from plotroom.core.github import valid_git_sha
from plotroom.ports.clock import Clock


def _check_budget(api: GitHubReadClient) -> None:
    # Preserve the enclosing forced or scale allowance. Neither read may spend gate reserve.
    budget = api.budget
    if budget is not None and (budget.cooling() or not budget.can_spend(gate_only=False)):
        raise GitHubUnavailable("branch activity read deferred")


async def fetch_branch_activity(
    api: GitHubReadClient, client: httpx.AsyncClient, token: str, branch: str, clock: Clock
) -> BranchObservation:
    """Only return a complete observation. A failed attempt must invalidate the quiet span.

    Query by head even before a pull request exists. More than one page is already
    evidence against quiet, so refuse a partial set without spending more requests.
    """
    if not branch or any(part in ("", ".", "..") for part in branch.split("/")):
        raise ValueError("invalid branch name")
    repository = api.repository
    owner = repository.split("/", 1)[0]
    started = clock.now()
    opened: set[int] = set()
    try:
        _check_budget(api)
        tip = obj(await api.get(client, token, f"/branches/{quote(branch, safe='')}"))
        sha = string(obj(tip["commit"])["sha"])
        if tip["name"] != branch or not valid_git_sha(sha):
            raise GitHubReplyError("GitHub returned an invalid branch tip")
        _check_budget(api)
        pulls, more = await api.page(
            client,
            token,
            "/pulls",
            1,
            params={"state": "open", "head": f"{owner}:{branch}"},
            verify_terminal=True,
        )
        if more:
            raise GitHubReplyError("GitHub returned a partial set of branch pull requests")
        for pull in pulls:
            head = obj(pull["head"])
            pr = number(pull["number"])
            if (
                pr in opened
                or pull["state"] != "open"
                or string(obj(obj(pull["base"])["repo"])["full_name"]).lower() != repository.lower()
                or string(obj(head["repo"])["full_name"]).lower() != repository.lower()
                or head["ref"] != branch
                or head["sha"] != sha
            ):
                raise GitHubReplyError("GitHub returned inconsistent branch pull requests")
            opened.add(pr)
    except KeyError, GitHubShapeError:
        raise GitHubReplyError("GitHub returned incomplete branch evidence") from None
    return BranchObservation(repository, branch, started, sha, tuple(sorted(opened)))
