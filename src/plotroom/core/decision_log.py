"""Resolve external log entries as unverified metadata without opening the target."""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast
from urllib.parse import urlsplit

from plotroom.core.ask_checks import ASK_BURIED, ASK_OPTIONLESS, ASK_ORPHANED, ASK_STALE
from plotroom.core.events import LedgerError, format_time

type ReferenceKind = Literal["ask", "decision"]

REFERENCE_PREFIXES = {"decision": "dec_ref_", "ask": "ask_ref_"}
_SLOT = "{entry_id}"
_ENTRY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_HOST_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def validate_pattern(pattern: str) -> str:
    """Validate the literal path or fixed HTTPS origin before substituting one ID."""
    invalid = "decision_log requires a file path or HTTPS URL with one {entry_id}"
    if (
        pattern.count(_SLOT) != 1
        or not pattern.isprintable()
        or pattern.strip() != pattern
        or any(char in pattern.replace(_SLOT, "") for char in "{}\\%?")
        or pattern.startswith("//")
    ):
        raise ValueError(invalid)
    try:
        url = urlsplit(pattern)
        port = url.port
    except ValueError:
        raise ValueError(invalid) from None
    if url.scheme or url.netloc:
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or _SLOT in url.netloc
            or url.netloc.endswith(":")
            or port == 0
            or any(char.isspace() for char in pattern)
            or not all(_HOST_LABEL.fullmatch(label) for label in url.hostname.split("."))
        ):
            raise ValueError(invalid)
    elif ":" in pattern or "#" in pattern:
        raise ValueError(invalid)
    if ".." in url.path.split("/"):
        raise ValueError(invalid)
    return pattern


@dataclass(frozen=True)
class DecisionLogRef:
    id: str
    kind: ReferenceKind
    entry_id: str
    locator: str
    recorded_by: str
    created_at: str
    posted_at: str | None = None
    option_count: int | None = None
    settled_by: str | None = None

    def render(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            f"{self.kind}_id": self.id,
            "mode": "reference",
            "verified": False,
            "entry_id": self.entry_id,
            "locator": self.locator,
            "recorded_by": self.recorded_by,
            "created_at": self.created_at,
        }
        if self.kind == "ask":
            metadata = {"posted_at": self.posted_at, "option_count": self.option_count}
            result.update(
                **metadata,
                settled_by=self.settled_by,
                missing=[key for key, value in metadata.items() if value is None],
                unavailable=[ASK_BURIED, ASK_ORPHANED],
            )
        return result


def reference_fields(
    kind: ReferenceKind, args: dict[str, Any]
) -> tuple[str, str | None, int | None]:
    """Check the entire argument object, including on retries before comparing JSON."""
    if set(args) != {"reference"} or not isinstance(args["reference"], dict):
        raise LedgerError("invalid", "a reference cannot include copy fields")
    data = cast("dict[str, Any]", args["reference"])
    allowed = {"entry_id", "posted_at", "option_count"} if kind == "ask" else {"entry_id"}
    entry = data.get("entry_id")
    if not data.keys() <= allowed or not isinstance(entry, str) or not _ENTRY.fullmatch(entry):
        raise LedgerError("invalid", "invalid reference fields or entry_id")
    count = data.get("option_count")
    if "option_count" in data and (type(count) is not int or not 0 <= count < 2**63):
        raise LedgerError("invalid", "option_count must be a nonnegative integer")
    posted = data.get("posted_at")
    if "posted_at" in data:
        try:
            if not isinstance(posted, str) or not _TIMESTAMP.fullmatch(posted):
                raise ValueError
            # isoformat pads years to four digits on every platform.
            utc = datetime.fromisoformat(posted).astimezone(UTC)
            posted = utc.isoformat(timespec="microseconds").replace("+00:00", "Z")
        except ValueError, OverflowError:
            raise LedgerError("invalid", "posted_at must be an RFC 3339 timestamp") from None
    return entry, posted, count


def make_reference(
    kind: ReferenceKind,
    args: dict[str, Any],
    *,
    pattern: str | None,
    recorded_by: str,
    now: datetime,
) -> DecisionLogRef:
    entry, posted, count = reference_fields(kind, args)
    if pattern is None:
        raise LedgerError("unavailable", "the project has no decision_log configured")
    try:
        locator = validate_pattern(pattern).replace(_SLOT, entry)
    except ValueError:
        raise LedgerError("invalid", "invalid project decision_log pattern") from None
    # A private search hit includes the local ID even when its excerpt is truncated.
    return DecisionLogRef(
        f"{REFERENCE_PREFIXES[kind]}{uuid.uuid7()}",
        kind,
        entry,
        locator,
        recorded_by,
        format_time(now),
        posted,
        count,
    )


def reference_conditions(
    ref: DecisionLogRef, *, now: datetime, stale_days: int
) -> dict[str, bool | None]:
    """Only explicit posting and option metadata can establish a pending condition."""
    if ref.settled_by is not None:
        return {ASK_BURIED: None, ASK_ORPHANED: None, ASK_STALE: False, ASK_OPTIONLESS: False}
    stale = None
    if ref.posted_at is not None:
        age = now - datetime.fromisoformat(ref.posted_at)
        stale = (age.days, age.seconds, age.microseconds) > (stale_days, 0, 0)
    return {
        ASK_BURIED: None,
        ASK_ORPHANED: None,
        ASK_STALE: stale,
        ASK_OPTIONLESS: None if ref.option_count is None else ref.option_count == 0,
    }
