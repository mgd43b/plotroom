"""Decision log references are immutable metadata, never a source of human words."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from plotroom.core.ask_checks import ASK_BURIED, ASK_OPTIONLESS, ASK_ORPHANED, ASK_STALE
from plotroom.core.decision_log import make_reference, reference_conditions, validate_pattern
from plotroom.core.events import LedgerError

NOW = datetime(2026, 12, 19, 12, tzinfo=UTC)
PATTERN = "https://example.org:8443/log/#{entry_id}"


@pytest.mark.parametrize(
    "pattern",
    [
        "",
        "no-id",
        "{entry_id}/{entry_id}",
        "{other}/{entry_id}",
        "{entry_id!r}",
        "../{entry_id}",
        "/safe/../{entry_id}",
        "file:///tmp/{entry_id}",
        "//example.org/{entry_id}",
        "http://example.org/{entry_id}",
        "https://{entry_id}.example.org/log",
        "https://example.org@other.example/{entry_id}",
        "https://example.org\\@other.example/{entry_id}",
        "https://example.org:99999/{entry_id}",
        "https:///{entry_id}",
        "https://example.org/%2e%2e/{entry_id}",
        "https://example.org/{entry_id}?secret=1",
        "https://exa\nmple.org/{entry_id}",
        "/log/\x00/{entry_id}",
    ],
)
def test_rejects_unsafe_patterns_without_echoing_them(pattern: str) -> None:
    with pytest.raises(ValueError, match="decision_log") as invalid:
        validate_pattern(pattern)
    assert not pattern or pattern not in str(invalid.value)


@pytest.mark.parametrize(
    "entry",
    [
        None,
        True,
        1,
        [],
        {},
        "",
        ".",
        "..",
        "./aaa",
        "/id",
        r"..\id",
        "%2f",
        "a@b",
        "?query",
        "#a",
        "a b",
        "a\n",
        "é",
        "z" * 129,
    ],
)
def test_rejects_nonidentifiers_without_disclosing_pattern(entry: Any) -> None:
    with pytest.raises(LedgerError) as refusal:
        make_reference(
            "decision",
            {"reference": {"entry_id": entry}},
            pattern=PATTERN,
            recorded_by="orchestrator",
            now=NOW,
        )
    assert refusal.value.code == "invalid"
    assert "example.org" not in str(refusal.value)


@pytest.mark.parametrize(
    "metadata",
    [{"option_count": n} for n in (True, "1", -1, 1.0, None, 2**63)]
    + [
        {"posted_at": stamp}
        for stamp in (
            None,
            42,
            "yesterday",
            "2026-12-19",
            "2026-12-19T12:00:00",
            "0001-01-01T00:00:00+01:00",
            "2026-12-19X12:00:00Z",
        )
    ]
    + [{"text": "words"}, {"locator": "elsewhere"}, {"unknown": 2}],
)
def test_rejects_nonmetadata_or_ambiguous_ask_fields(metadata: dict[str, Any]) -> None:
    with pytest.raises(LedgerError) as refusal:
        make_reference(
            "ask",
            {"reference": {"entry_id": "a", **metadata}},
            pattern=PATTERN,
            recorded_by="orchestrator",
            now=NOW,
        )
    assert refusal.value.code == "invalid"


def test_resolution_is_pure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def unexpected_io(*args: Any, **kwargs: Any) -> None:
        pytest.fail("reference resolution attempted I/O")

    path = tmp_path / "entry.md"
    path.write_text("external words")
    with monkeypatch.context() as guard:
        for operation in ("builtins.open", "io.open", "os.open", "socket.socket.connect"):
            guard.setattr(operation, unexpected_io)
        for pattern in (str(tmp_path / "{entry_id}.md"), PATTERN):
            ref = make_reference(
                "decision",
                {"reference": {"entry_id": "entry"}},
                pattern=pattern,
                recorded_by="orchestrator",
                now=NOW,
            )
            assert "external words" not in str(ref.render())


def test_render_preserves_metadata_and_condition_boundaries(tmp_path: Path) -> None:
    entry = "A-123.4_case"
    decision = make_reference(
        "decision",
        {"reference": {"entry_id": entry}},
        pattern=str(tmp_path / "log" / "{entry_id}.md"),
        recorded_by="orchestrator",
        now=NOW,
    )
    assert decision.id.startswith("dec_ref_")
    assert decision.render() == {
        "decision_id": decision.id,
        "mode": "reference",
        "verified": False,
        "recorded_by": "orchestrator",
        "entry_id": entry,
        "locator": str(tmp_path / "log" / f"{entry}.md"),
        "created_at": "2026-12-19T12:00:00.000000Z",
    }
    assert not (tmp_path / "log").exists()
    ask = make_reference(
        "ask",
        {
            "reference": {
                "entry_id": entry,
                "posted_at": "2026-12-12T05:00:00-07:00",
                "option_count": 0,
            }
        },
        pattern=PATTERN,
        recorded_by="orchestrator",
        now=NOW,
    )
    assert ask.id.startswith("ask_ref_")
    assert ask.locator == f"https://example.org:8443/log/#{entry}"
    assert ask.posted_at == "2026-12-12T12:00:00.000000Z"
    assert ask.render()["unavailable"] == [ASK_BURIED, ASK_ORPHANED]
    assert reference_conditions(ask, now=NOW, stale_days=7) == {
        ASK_BURIED: None,
        ASK_ORPHANED: None,
        ASK_OPTIONLESS: True,
        ASK_STALE: False,
    }
    assert reference_conditions(ask, now=NOW + timedelta(microseconds=1), stale_days=7)[ASK_STALE]
    settled = replace(ask, settled_by="dec_verified")
    assert not any(reference_conditions(settled, now=NOW, stale_days=1).values())


def test_explicit_early_year_survives_storage_and_reconciliation() -> None:
    ref = make_reference(
        "ask",
        {"reference": {"entry_id": "a", "posted_at": "0001-01-01T00:00:00Z"}},
        pattern=PATTERN,
        recorded_by="orchestrator",
        now=NOW,
    )
    assert ref.posted_at == "0001-01-01T00:00:00.000000Z"
    assert reference_conditions(ref, now=NOW, stale_days=7)[ASK_STALE]


def test_missing_metadata_remains_unknown_even_after_recording_date_ages() -> None:
    ask = make_reference(
        "ask",
        {"reference": {"entry_id": "a"}},
        pattern="log/{entry_id}",
        recorded_by="orchestrator",
        now=NOW,
    )
    assert ask.render()["missing"] == ["posted_at", "option_count"]
    assert ask.render()["posted_at"] is None
    assert ask.render()["option_count"] is None
    assert reference_conditions(ask, now=NOW + timedelta(days=100), stale_days=7) == {
        ASK_BURIED: None,
        ASK_ORPHANED: None,
        ASK_OPTIONLESS: None,
        ASK_STALE: None,
    }
