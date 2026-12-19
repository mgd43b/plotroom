"""Claim decisions from ledger events and verified observations, without a running project."""

from dataclasses import asdict, replace
from datetime import datetime, timedelta
from typing import Any

import pytest

from fakes import START, FixedClock
from plotroom.core.claim_activity import BranchActivity, BranchObservation, ItemActivity
from plotroom.core.events import Event, LedgerError, format_time
from plotroom.core.lanes import Lane
from plotroom.core.quiet_window import ClaimLink, quiet_claim_since

REPO = "org/demo"
LANE = Lane("build", "alice", ("#1", "#2", "1"), "feature/one", branch_pattern="feature/*")
FIRST = ClaimLink("#1", "feature/one", START)
SECOND = ClaimLink("#2", "feature/two", START)
WINDOW = timedelta(seconds=60)
FRESH = timedelta(seconds=40)
SHA = "a" * 40


def heartbeat(clock: FixedClock, seq: int, **args: Any) -> Event:
    fields = {"role": "worker:alice", "args": {"lane": "build", "item": "ORG/demo#01", **args}}
    return Event(
        seq,
        str(seq),
        "core",
        "core.lane_update",
        str(seq),
        None,
        fields,
        "",
        format_time(clock.now()),
    )


def message(clock: FixedClock, seq: int) -> Event:
    return Event(
        seq,
        str(seq),
        "claude",
        "claude.session_message",
        str(seq),
        LANE.id,
        {"worker": "alice", "item": "#1"},
        "#2",
        format_time(clock.now()),
    )


def observation(clock: FixedClock, branch: str, sha: str = SHA, *pulls: int) -> BranchObservation:
    return BranchObservation(REPO, branch, clock.now(), sha, pulls)


class Window:
    def __init__(self) -> None:
        self.clock = FixedClock()
        self.work = {i: ItemActivity.for_item(REPO, LANE, i) for i in LANE.work_items}
        self.remote = {link.branch: BranchActivity() for link in (FIRST, SECOND)}
        self.poll()

    def poll(self, seconds: int = 0, sha: str = SHA, *pulls: int) -> None:
        self.clock.advance(seconds)
        for branch, activity in self.remote.items():
            read = (
                observation(self.clock, branch, sha, *pulls)
                if branch == FIRST.branch
                else observation(self.clock, branch)
            )
            self.remote[branch] = activity.observe(read, fresh_for=FRESH)

    def quiet(
        self,
        *links: ClaimLink,
        window: timedelta | None = WINDOW,
        lanes: tuple[Lane, ...] = (LANE,),
    ) -> datetime | None:
        return quiet_claim_since(
            LANE,
            links,
            repository=REPO,
            lanes=lanes,
            items=self.work,
            branches=self.remote,
            now=self.clock.now(),
            window=window,
            fresh_for=FRESH,
        )


@pytest.mark.parametrize("kind", ["heartbeat", "message"])
def test_item_report_is_local_to_its_assignment_and_replay_keeps_original_time(kind: str) -> None:
    w = Window()
    w.poll(30)
    event = heartbeat(w.clock, 1) if kind == "heartbeat" else message(w.clock, 1)
    for key, item in w.work.items():
        w.work[key] = item.reported(event)
    w.poll(30)
    assert w.quiet(FIRST) is None
    assert w.quiet(SECOND) == START
    assert w.quiet(FIRST, SECOND) is None
    assert w.work["1"].last_seq == 0  # bare BMad id, separate from issue #1
    item = w.work["#1"]
    assert item.reported(replace(event, observed_at=format_time(w.clock.now()))) == item
    w.poll(30)
    assert w.quiet(FIRST, SECOND) == START + timedelta(seconds=30)


def test_only_assigned_items_and_bound_typed_reports_count() -> None:
    clock = FixedClock()
    item = ItemActivity.for_item(REPO, LANE, "org/demo#1")
    assert item.item == "#1"
    with pytest.raises(LedgerError):
        ItemActivity.for_item(REPO, LANE, "#3")
    event = message(clock, 1)
    for unrelated in (
        replace(event, fields={"worker": "alice"}, body="working on #1"),
        replace(event, lane_id="sibling"),
        replace(event, fields={"worker": "bob", "item": "#1"}),
        replace(event, fields={"worker": "alice", "item": 1}),
        replace(event, fields={"worker": "alice", "item": "other/demo#1"}),
        replace(event, source="github", kind="github.push"),
        heartbeat(clock, 2, lane="sibling"),
        heartbeat(clock, 3, item="#2"),
        heartbeat(clock, 4, unpushed="no"),
    ):
        assert item.reported(unrelated) == item


def test_only_an_explicit_worker_clear_lifts_the_unpushed_veto() -> None:
    w = Window()
    pending = w.work["#1"].reported(heartbeat(w.clock, 1, unpushed=True))
    w.work["#1"] = ItemActivity(**asdict(pending))
    w.poll(30)
    w.poll(30)
    w.poll(30)
    assert w.quiet(FIRST, SECOND) is None
    assert w.quiet(SECOND) == START
    wrong = heartbeat(w.clock, 3, unpushed=False)
    for role in ("worker:bob", "orchestrator"):
        assert pending.reported(replace(wrong, fields={**wrong.fields, "role": role})) == pending
    pending = pending.reported(heartbeat(w.clock, 4)).reported(message(w.clock, 5))
    assert pending.unpushed
    assert pending.reported(wrong).unpushed
    w.work["#1"] = pending.reported(heartbeat(w.clock, 6, unpushed=False))
    assert not w.work["#1"].unpushed
    assert w.quiet(FIRST) is None
    w.poll(30)
    w.poll(30)
    assert w.quiet(FIRST) == START + timedelta(seconds=90)


def test_baseline_duplicate_poll_changed_head_and_old_read() -> None:
    w = Window()
    old = observation(w.clock, FIRST.branch)
    w.poll(30)
    w.poll(29)
    assert w.quiet(FIRST) is None
    w.poll(1, "b" * 40)
    assert w.quiet(FIRST) is None
    assert w.quiet(SECOND) == START
    branch = w.remote[FIRST.branch]
    assert branch.observe(old, fresh_for=FRESH) == branch
    w.poll(30, "b" * 40)
    w.poll(30, "b" * 40)
    assert w.quiet(FIRST) == START + WINDOW


def test_open_pull_protects_the_whole_lifetime_and_closure_starts_quiet() -> None:
    w = Window()
    for _ in range(5):
        w.poll(30, SHA, 42)
        assert w.quiet(FIRST) is None
    w.poll(30)
    closed = w.clock.now()
    assert w.quiet(FIRST) is None
    w.poll(30)
    w.poll(30)
    assert w.quiet(FIRST) == closed


def test_default_off_and_missing_ambiguous_or_stale_evidence_hold() -> None:
    w = Window()
    w.poll(30)
    w.poll(30)
    assert w.quiet(FIRST) == START
    assert w.quiet(FIRST, window=None) is None
    assert w.quiet() is None
    assert w.quiet(replace(FIRST, item="#3")) is None
    assert w.quiet(replace(FIRST, linked_at=w.clock.now())) is None
    assert w.quiet(SECOND, lanes=(LANE, replace(LANE, id="sibling"))) is None
    assert w.quiet(SECOND, lanes=(LANE, replace(LANE, id="other", branch=SECOND.branch))) is None
    w.clock.advance(41)
    assert w.quiet(FIRST) is None
    w.poll()
    assert w.quiet(FIRST) is None  # a gap requires a new baseline
    w.poll(30)
    w.poll(30)
    assert w.quiet(FIRST) == START + timedelta(seconds=101)
    w.remote[FIRST.branch] = w.remote[SECOND.branch]
    assert w.quiet(FIRST) is None
    del w.remote[FIRST.branch]
    assert w.quiet(FIRST) is None
    del w.work[SECOND.item]
    assert w.quiet(SECOND) is None


def test_incomplete_or_conflicting_read_breaks_quiet_until_a_new_full_window() -> None:
    w = Window()
    w.poll(30)
    w.poll(30)
    assert w.quiet(FIRST) == START
    w.clock.advance(1)
    failed = BranchObservation(REPO, FIRST.branch, w.clock.now())
    w.remote[FIRST.branch] = w.remote[FIRST.branch].observe(failed, fresh_for=FRESH)
    assert w.quiet(FIRST) is None
    w.poll(1)
    recovered = w.clock.now()
    assert w.quiet(FIRST) is None
    w.poll(30)
    w.poll(30)
    assert w.quiet(FIRST) == recovered
    w.poll(0, "c" * 40)
    assert w.quiet(FIRST) is None
    assert w.quiet(SECOND) == START


@pytest.mark.parametrize("pulls", [(9,), None])
def test_restored_quiet_timestamp_cannot_override_last_observation(
    pulls: tuple[int, ...] | None,
) -> None:
    w = Window()
    w.poll(30)
    w.poll(30)
    current = observation(w.clock, FIRST.branch)
    w.remote[FIRST.branch] = BranchActivity(replace(current, open_pulls=pulls), START)
    assert w.quiet(FIRST) is None


def test_fresh_read_cannot_establish_quiet_for_a_newer_mapping() -> None:
    w = Window()
    w.poll(30)
    w.poll(30)
    w.clock.advance(1)
    link = replace(FIRST, linked_at=w.clock.now())
    w.clock.advance(30)
    assert w.quiet(link, window=timedelta(seconds=30)) is None
