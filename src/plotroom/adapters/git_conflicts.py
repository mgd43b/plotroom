"""Use only objects from a trusted local Git directory. All writes go to scratch."""

import asyncio
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

from plotroom.core.github import valid_git_sha
from plotroom.ports.conflicts import Result


class GitConflicts:
    def __init__(self, mirror: Path, *, timeout: float = 10) -> None:
        self._objects = mirror.absolute() / "objects"
        self._timeout = timeout

    async def compare(self, left: str, right: str) -> Result:
        code = await asyncio.to_thread(self._git, left, right, ancestry=False)
        if code == 0:
            return "clean"
        return "conflict" if code == 1 else "unknown"

    async def is_ancestor(self, ancestor: str, tip: str) -> bool:
        return await asyncio.to_thread(self._git, ancestor, tip, ancestry=True) == 0

    def _git(self, left: str, right: str, *, ancestry: bool) -> int | None:
        if not valid_git_sha(left) or not valid_git_sha(right):
            return None
        try:
            if not self._objects.is_dir():
                return None
            with TemporaryDirectory() as directory:
                # An empty bare repository needs no init, templates, mirror config or refs.
                root = Path(directory)
                (root / "objects" / "info").mkdir(parents=True)
                (root / "refs").mkdir()
                (root / "HEAD").write_text("ref: refs/heads/unused\n")
                (root / "objects/info/alternates").write_text(str(self._objects) + "\n")
                args = (
                    ["merge-base", "--is-ancestor"]
                    if ancestry
                    else ["merge-tree", "--write-tree", "--name-only", "--no-messages"]
                )

                def run_git(command: list[str], stream: BinaryIO | int) -> int:
                    return subprocess.run(  # noqa: S603
                        ["git", *command, left, right],  # noqa: S607
                        env={
                            "PATH": os.environ.get("PATH", os.defpath),
                            "HOME": directory,
                            "GIT_DIR": directory,
                            "GIT_CONFIG_NOSYSTEM": "1",
                            "GIT_CONFIG_GLOBAL": os.devnull,
                            "GIT_ATTR_NOSYSTEM": "1",
                            "GIT_NO_REPLACE_OBJECTS": "1",
                            "GIT_NO_LAZY_FETCH": "1",
                            "GIT_ALLOW_PROTOCOL": "",
                        },
                        cwd=root,
                        stdin=subprocess.DEVNULL,
                        stdout=stream,
                        stderr=subprocess.DEVNULL,
                        timeout=self._timeout,
                        check=False,
                    ).returncode

                output = root / "result"
                with output.open("wb") as stream:
                    code = run_git(args, stream)
                # merge-tree can exit 1 for a missing object too. Require a result tree.
                if not ancestry:
                    with output.open("rb") as result:
                        tree = result.readline(42)
                    if len(tree) != 41 or not valid_git_sha(tree[:40].decode("ascii", "ignore")):
                        return None
                    # A fast-forward can produce a tree without reading its blobs.
                    if (
                        code == 0
                        and run_git(
                            ["rev-list", "--objects", "--no-walk", "--missing=error"],
                            subprocess.DEVNULL,
                        )
                        != 0
                    ):
                        return None
                return code
        except OSError, subprocess.TimeoutExpired:
            return None
