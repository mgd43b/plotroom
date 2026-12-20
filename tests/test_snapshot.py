import json

import httpx
import pytest

from fakes import FixedClock
from plotroom.adapters.github.budget import RateBudget
from plotroom.adapters.github.enterprise import GitHubEnterprise, rest_operation
from plotroom.core.envelope import ok
from plotroom.core.events import LedgerError
from plotroom.core.github import GitHubSummary
from plotroom.core.lanes import Lane
from plotroom.core.next_items import Item
from plotroom.core.snapshot import estimate_tokens, render_next, render_search, render_snapshot
from plotroom.ports.search import SearchHit, SearchPage


def test_empty_board() -> None:
    board = render_snapshot("demo", 0, [], {}, 2000)
    assert board == {
        "project": "demo",
        "cursor": 0,
        "lanes": {},
        "open_items": {},
        "claims": 0,
        "overlaps": 0,
        "items": [],
        "left_out": 0,
    }


def test_estimator_counts_utf8_bytes() -> None:
    assert estimate_tokens("🧪🧪a") == 3
    assert estimate_tokens(json.dumps({})) == 1


def test_search_keeps_its_top_hit_when_its_excerpt_exceeds_the_budget() -> None:
    first = SearchHit("evt_first", "switchboard.message", "needle " + "🧪" * 233)
    second = SearchHit("evt_second", "switchboard.message", "another needle")
    page = render_search(SearchPage((first, second), 3), 256)
    assert page["hits"][0] == {
        "id": first.id,
        "kind": first.kind,
        "excerpt": first.excerpt[:80] + "…",
    }
    assert page["hits"][1]["id"] == second.id
    assert page["omitted"] == 1
    assert estimate_tokens(json.dumps(ok(page), ensure_ascii=False, indent=2)) <= 256


def test_next_pages_include_ids_for_oversize_items() -> None:
    items = [
        Item(
            f"item_{i}",
            "fixture",
            str(i),
            str(i),
            "orchestrator",
            1,
            "open",
            i,
            None,
            i,
            {"text": "x" * 1024},
            (),
        )
        for i in range(1, 20)
    ]
    offset = 0
    ids: list[str] = []
    while offset < len(items):
        page = render_next(len(items), items[offset:], offset, 256)
        assert estimate_tokens(json.dumps(ok(page), indent=2)) <= 256
        assert all(row["details_omitted"] for row in page["items"])
        ids.extend(row["id"] for row in page["items"])
        following: int = page.get("next_offset", len(items))
        assert following > offset
        offset = following
    assert ids == [item.id for item in items]


def test_empty_lane_page_metadata_is_included_in_the_budget() -> None:
    lane = Lane("lane", "fixture", (), "demo")
    counts = {"active": 1}
    summary = render_snapshot("demo", 1, [], counts, 2000)
    summary_budget = estimate_tokens(json.dumps(ok(summary), indent=2))
    with pytest.raises(LedgerError, match="snapshot summary exceeds"):
        render_snapshot("demo", 1, [], counts, summary_budget, lane_details=[lane], lane_offset=1)
    page = render_snapshot("demo", 1, [], counts, 256, lane_details=[lane], lane_offset=1)
    assert page["lane_details"] == []
    assert estimate_tokens(json.dumps(ok(page), indent=2)) <= 256


def degraded_host() -> GitHubEnterprise:
    host = GitHubEnterprise("https://ghes.example.com")
    for path in (
        "/actions/runs",
        "/actions/workflows",
        "/actions/jobs/1",
        "/actions/artifacts/1",
        "/git/trees/1",
        "/git/blobs/1",
        "/commits/1/check-runs",
        "/check-runs/1/annotations",
        "/issues/1/sub_issues",
        "/milestones",
    ):
        host.observe(rest_operation(path), httpx.Response(404, json={"message": "synthetic"}))
    assert len(host.report()["failures"]) == 10
    return host


@pytest.mark.parametrize("count", [0, 1, 23])
def test_capability_failures_fit_minimum_board(count: int) -> None:
    host = degraded_host()
    spend = RateBudget(FixedClock())
    with spend.calling("cycle"):
        spend.start()
    spend.progress = (140, 10)
    github = GitHubSummary(
        150,
        "2026-12-19T12:00:00Z",
        age_seconds=42,
        capabilities=host.report(),
        poll=spend.report() if count == 23 else None,
        holding_until="2026-12-19T12:05:00Z" if count == 23 else None,
        last_webhook_poll_at="2026-12-19T12:00:20Z" if count == 23 else None,
    )
    lanes = [
        Lane(f"fixture-github-capability-lane-{i}", "fixture", (), "x" * 512) for i in range(count)
    ]
    items = [
        Item("item", "fixture", "a", "a", "worker", 1, "open", 1, None, 1, {"body": "x" * 512}, ())
    ]
    counts = {"active": count} if count else {}
    offset = 0
    seen: list[str] = []
    while True:
        board = render_snapshot(
            "demo",
            1,
            items,
            counts,
            256,
            lane_details=lanes,
            lane_offset=offset,
            github=github,
            trigger_counts={"active": 1, "fired": 2} if count == 23 else None,
        )
        assert estimate_tokens(json.dumps(ok(board), ensure_ascii=False, indent=2)) <= 256
        assert board["open_prs"] == 150
        assert board["lanes"] == counts
        assert board["open_items"] == {"fixture": 1}
        assert board["left_out"] == 1
        summary = board["github"]
        assert summary["available"] is True
        assert summary["age_seconds"] == 42
        assert summary["as_of"] == github.as_of
        assert summary["capabilities"] == {"failed_operations": 10, "details_omitted": True}
        if count == 23 and offset == 0:
            assert "poll" not in summary  # Even compact poll detail would crowd out the first lane.
        if lanes:
            assert board["lane_details"]
            seen.extend(row["id"] for row in board["lane_details"])
        if "next_lane_offset" not in board:
            break
        assert offset < board["next_lane_offset"] == len(seen)
        offset = board["next_lane_offset"]
    assert seen == [lane.id for lane in lanes]
    assert github.capabilities == host.report()


def test_capabilities_keep_full_detail_when_it_fits() -> None:
    host = degraded_host()
    github = GitHubSummary(150, None, capabilities=host.report())
    board = render_snapshot("demo", 1, [], {}, 2000, github=github)
    assert board["github"]["capabilities"] == host.report()
    assert "synthetic" not in json.dumps(board)
    assert estimate_tokens(json.dumps(ok(board), ensure_ascii=False, indent=2)) <= 2000


def test_last_lane_needs_no_extra_offset_with_capabilities() -> None:
    host = degraded_host()
    github = GitHubSummary(150, None, capabilities=host.report())
    lanes = [Lane("lane", "fixture", (), "x" * 10000)]
    counts = {"active": 1}
    board = render_snapshot("demo", 1, [], counts, 2000, lane_details=lanes, github=github)
    budget = estimate_tokens(json.dumps(ok(board), ensure_ascii=False, indent=2))
    exact = render_snapshot("demo", 1, [], counts, budget, lane_details=lanes, github=github)
    assert exact == board
    assert exact["github"]["capabilities"] == host.report()


def test_compaction_keeps_a_short_freeze_reason_and_unavailable_status() -> None:
    github = GitHubSummary(150, None, capabilities=degraded_host().report())
    board = render_snapshot(
        "demo", 1, [], {}, 256, github=github, github_error="offline", freeze_reason="release"
    )
    assert board["freezes"] == {"deploy": {"reason": "release"}}
    assert board["github"]["available"] is False
    assert board["github"]["error"] == "offline"
    assert board["github"]["capabilities"]["failed_operations"] == 10
    assert estimate_tokens(json.dumps(ok(board), ensure_ascii=False, indent=2)) <= 256
