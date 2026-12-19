"""Current pins, completed comparisons, and delivery receipts in the project database."""

import json
from dataclasses import asdict

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from plotroom.ports.conflicts import Candidate, Comparison, Landing, Result


async def candidates(db: AsyncConnection, repo: str) -> dict[int, Candidate]:
    pins = await db.scalar(
        text("SELECT pins FROM conflict_candidate WHERE repository=:repo"), {"repo": repo}
    )
    if pins is None:
        return {}
    data = json.loads(pins)
    if "sha" in data:  # Single candidate persisted before 0035.
        data = {"-1": data}
    return {
        int(peer): Candidate(c["sha"], c["tip"], tuple((n, sha) for n, sha in c["members"]))
        for peer, c in data.items()
    }


async def set_candidates(
    db: AsyncConnection, repo: str, value: dict[int, Candidate], *, withdraw: bool
) -> None:
    if withdraw:
        for peer, previous in (await candidates(db, repo)).items():
            if previous != value.get(peer):
                await db.execute(
                    text("DELETE FROM conflict_pending WHERE repository=:repo AND candidate=:sha"),
                    {"repo": repo, "sha": previous.sha},
                )
    await db.execute(text("DELETE FROM conflict_candidate WHERE repository=:repo"), {"repo": repo})
    if value:
        await db.execute(
            text("INSERT INTO conflict_candidate VALUES (:repo,:pins)"),
            {"repo": repo, "pins": json.dumps({k: asdict(c) for k, c in value.items()})},
        )


async def prune(db: AsyncConnection, repo: str, branch: str, tip: str, queue: str) -> None:
    # The PR comparison has no default-branch input. Keep it across a tip move.
    await db.execute(
        text("""
        DELETE FROM conflict_comparisons AS c WHERE repository=:repo AND (
          NOT EXISTS (SELECT 1 FROM github_pull_requests p WHERE p.repository=:repo
            AND p.number=c.pr AND p.state='open' AND p.complete AND p.head_sha=c.head)
          OR (peer>0 AND NOT EXISTS (SELECT 1 FROM github_pull_requests p
            WHERE p.repository=:repo AND p.number=c.peer AND p.state='open'
              AND p.complete AND p.head_sha=c.other))
          OR (peer=0 AND (context!=:branch OR other!=:tip))
          OR (peer<0 AND context NOT IN (SELECT value FROM json_each(:queue))))
        """),
        {"repo": repo, "branch": branch, "tip": tip, "queue": queue},
    )
    # The merged blocker drops out of the comparison cache immediately. Its links
    # outlive that eviction, through both SHA enrichment and the mirror catching up.
    await db.execute(
        text("""
        DELETE FROM conflict_pending AS c WHERE repository=:repo AND EXISTS (
          SELECT 1 FROM github_pull_requests w
          JOIN github_pull_requests b ON b.repository=w.repository AND b.number=c.blocker
          WHERE w.repository=:repo AND w.number=c.waiting AND w.complete AND b.complete
            AND (w.state!='open' OR b.state='closed' OR b.head_sha!=c.blocking_head
              OR (w.head_sha!=c.waiting_head AND b.state!='merged')
              OR (c.candidate!='' AND b.state='merged' AND b.merge_commit_sha!=c.candidate)))
        """),
        {"repo": repo},
    )


async def save(db: AsyncConnection, repo: str, rows: list[tuple[Comparison, Result]]) -> None:
    if not rows:
        return
    await db.execute(
        text("""
        INSERT OR REPLACE INTO conflict_comparisons
        (repository,pr,peer,head,other,context,result) VALUES
        (:repo,:pr,:peer,:head,:other,:context,:result)
        """),
        [{"repo": repo, **asdict(row), "result": status} for row, status in rows],
    )
    links = [
        {"repo": repo, "pr": a, "peer": b, "head": head, "other": other, "candidate": ""}
        for row, status in rows
        if status == "conflict" and row.peer > 0
        for a, b, head, other in (
            (row.pr, row.peer, row.head, row.other),
            (row.peer, row.pr, row.other, row.head),
        )
    ]
    queued = [row for row, status in rows if status == "conflict" and row.peer < 0]
    if queued:
        current = await candidates(db, repo)
        for row in queued:
            # Each member can supply proof, but only at this exact synthesized SHA.
            for number, head in current[row.peer].members:
                links.append(
                    {
                        "repo": repo,
                        "pr": row.pr,
                        "peer": number,
                        "head": row.head,
                        "other": head,
                        "candidate": row.other,
                    }
                )
    if links:
        await db.execute(
            text("""
            INSERT OR REPLACE INTO conflict_pending
            (repository,waiting,blocker,waiting_head,blocking_head,candidate)
            VALUES (:repo,:pr,:peer,:head,:other,:candidate)
            """),
            links,
        )


async def cache(db: AsyncConnection, repo: str, pr: int | None) -> dict[tuple[int, int], Result]:
    rows = await db.execute(
        text("""
        SELECT pr,peer,result FROM conflict_comparisons
        WHERE repository=:repo AND (:pr IS NULL OR pr=:pr OR peer=:pr)
        """),
        {"repo": repo, "pr": pr},
    )
    return {(row.pr, row.peer): row.result for row in rows}


async def warnings(db: AsyncConnection, repo: str) -> list[tuple[int, list[int]]]:
    # Keep the complete peer numbers for the summary in one compact row per PR.
    rows = await db.execute(
        text("""
        WITH pairs AS (
          SELECT pr,peer FROM conflict_comparisons WHERE repository=:repo AND result='conflict'
          UNION ALL
          SELECT peer,pr FROM conflict_comparisons
          WHERE repository=:repo AND result='conflict' AND peer>0
        )
        SELECT pr,json_group_array(peer) AS peers FROM pairs GROUP BY pr ORDER BY pr
        """),
        {"repo": repo},
    )
    return [(row.pr, sorted(json.loads(row.peers))) for row in rows]


async def pending(db: AsyncConnection, repo: str, offset: int, limit: int) -> list[Landing]:
    rows = await db.execute(
        text("""
        SELECT c.waiting,min(c.blocker),b.merge_commit_sha FROM conflict_pending c
        JOIN github_pull_requests b ON b.repository=c.repository AND b.number=c.blocker
        JOIN github_pull_requests w ON w.repository=c.repository AND w.number=c.waiting
        WHERE c.repository=:repo AND b.state='merged' AND b.complete
          AND b.merge_commit_sha IS NOT NULL AND w.state='open' AND w.complete
          AND (c.candidate='' OR c.candidate=b.merge_commit_sha)
          AND (NOT EXISTS (SELECT 1 FROM conflict_landings l WHERE l.repository=c.repository
            AND l.waiting=c.waiting AND l.sha=b.merge_commit_sha)
          OR EXISTS (SELECT 1 FROM next_items i WHERE i.state='snoozed'
            AND i.dedup_key='remerge_now:'||c.repository||':'||c.waiting||':'||b.merge_commit_sha))
        GROUP BY c.waiting,b.merge_commit_sha
        ORDER BY min(c.blocker),c.waiting LIMIT :limit OFFSET :offset
        """),
        {"repo": repo, "offset": offset, "limit": limit},
    )
    return [Landing(*row) for row in rows]


async def claim_landing(db: AsyncConnection, repo: str, landing: Landing) -> bool:
    row = await db.execute(
        text("""
        INSERT OR IGNORE INTO conflict_landings (repository,waiting,blocker,sha)
        SELECT c.repository,c.waiting,c.blocker,:sha FROM conflict_pending c
        JOIN github_pull_requests b ON b.repository=c.repository AND b.number=c.blocker
        WHERE c.repository=:repo AND c.waiting=:waiting AND c.blocker=:blocker
          AND (c.candidate='' OR c.candidate=:sha)
          AND b.state='merged' AND b.complete AND b.merge_commit_sha=:sha
        RETURNING waiting
        """),
        {"repo": repo, **asdict(landing)},
    )
    return row.first() is not None
