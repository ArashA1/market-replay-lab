"""Timezone-aware timestamp vocabulary."""

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum


def to_utc(value: datetime) -> datetime:
    """Validate a timezone-aware datetime and normalize it to UTC."""
    if not isinstance(value, datetime):
        raise TypeError("timestamp must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True, order=True)
class UtcTimestamp:
    """Canonical UTC timestamp used by persisted domain records."""

    value: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", to_utc(self.value))


@dataclass(frozen=True, slots=True)
class EffectiveTimeRange:
    """A half-open economic-effective period, distinct from knowledge timestamps."""

    effective_from: UtcTimestamp
    effective_until: UtcTimestamp | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.effective_from, UtcTimestamp):
            raise TypeError("effective_from must be a UtcTimestamp")
        if self.effective_until is not None and not isinstance(self.effective_until, UtcTimestamp):
            raise TypeError("effective_until must be a UtcTimestamp or None")
        if self.effective_until is not None and self.effective_until <= self.effective_from:
            raise ValueError("effective_until must be after effective_from")

    def contains(self, instant: UtcTimestamp) -> bool:
        """Return whether *instant* lies within this half-open economic period."""
        if not isinstance(instant, UtcTimestamp):
            raise TypeError("instant must be a UtcTimestamp")
        return instant >= self.effective_from and (
            self.effective_until is None or instant < self.effective_until
        )


class TimestampRole(StrEnum):
    """Distinct meanings of research-relevant timestamps."""

    SOURCE_EVENT_AT = "source_event_at"
    SOURCE_PUBLISHED_AT = "source_published_at"
    CALENDAR_EVENT_AT = "calendar_event_at"
    TRANSACTION_AT = "transaction_at"
    DISCLOSED_AT = "disclosed_at"
    FILING_ACCEPTED_AT = "filing_accepted_at"
    FIRST_SEEN_AT = "first_seen_at"
    PROVIDER_RECEIVED_AT = "provider_received_at"
    AVAILABLE_AT = "available_at"
    INGESTED_AT = "ingested_at"
    PARSED_AT = "parsed_at"
    ALERTED_AT = "alerted_at"
    EFFECTIVE_AT = "effective_at"
    REVISION_AT = "revision_at"
    RECORDED_AT = "recorded_at"
    DECISION_AT = "decision_at"


class TimestampQuality(StrEnum):
    """Whether a timestamp is known, conservatively inferred, or unavailable."""

    KNOWN = "known"
    INFERRED = "inferred"
    UNKNOWN = "unknown"
