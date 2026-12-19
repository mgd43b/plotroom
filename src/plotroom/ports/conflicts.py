"""Pinned, read-only inputs to textual merge advice."""

from dataclasses import dataclass
from typing import Literal, Protocol

type Result = Literal["clean", "conflict", "unknown"]


class ConflictChecker(Protocol):
    async def compare(self, left: str, right: str) -> Result: ...

    async def is_ancestor(self, ancestor: str, tip: str) -> bool:
        """True only for proven ancestry."""
        ...


@dataclass(frozen=True)
class Candidate:
    """One queue builder's synthesized commit and its ordered (PR, head) inputs."""

    sha: str
    tip: str
    members: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class Comparison:
    pr: int
    peer: int  # positive PR number, 0 for default, negative for queue candidates
    head: str
    other: str
    context: str = ""


@dataclass(frozen=True)
class Landing:
    waiting: int
    blocker: int
    sha: str
