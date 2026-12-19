"""Tests for canonical timezone-aware timestamps."""

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, cast

import pytest

from ai_trading_lab.domain.temporal import (
    TimestampQuality,
    TimestampRole,
    UtcTimestamp,
    to_utc,
)


def test_to_utc_normalizes_an_aware_datetime() -> None:
    source_zone = timezone(timedelta(hours=5, minutes=30))
    source = datetime(2026, 8, 5, 12, 15, tzinfo=source_zone)

    result = to_utc(source)

    assert result == datetime(2026, 8, 5, 6, 45, tzinfo=UTC)
    assert result.tzinfo is UTC


def test_utc_timestamp_normalizes_and_orders_values() -> None:
    source_zone = timezone(timedelta(hours=-7))
    earlier = UtcTimestamp(datetime(2026, 8, 5, 9, 0, tzinfo=source_zone))
    later = UtcTimestamp(datetime(2026, 8, 5, 17, 0, tzinfo=UTC))

    assert earlier.value == datetime(2026, 8, 5, 16, 0, tzinfo=UTC)
    assert earlier < later


def test_naive_or_untyped_timestamps_are_rejected() -> None:
    naive = datetime(2026, 8, 5, 12, 0)

    with pytest.raises(ValueError, match="timezone-aware"):
        to_utc(naive)
    with pytest.raises(ValueError, match="timezone-aware"):
        UtcTimestamp(naive)
    with pytest.raises(TypeError):
        to_utc(cast(Any, "2026-08-05T12:00:00Z"))
    with pytest.raises(TypeError):
        UtcTimestamp(cast(Any, "2026-08-05T12:00:00Z"))


def test_timestamp_roles_match_the_point_in_time_contract() -> None:
    assert {role.value for role in TimestampRole} == {
        "source_event_at",
        "source_published_at",
        "calendar_event_at",
        "transaction_at",
        "disclosed_at",
        "filing_accepted_at",
        "first_seen_at",
        "provider_received_at",
        "available_at",
        "ingested_at",
        "parsed_at",
        "alerted_at",
        "effective_at",
        "revision_at",
        "recorded_at",
        "decision_at",
    }

    with pytest.raises(ValueError):
        TimestampRole("published_at")


def test_timestamp_quality_has_known_inferred_and_unknown_states() -> None:
    assert {quality.value for quality in TimestampQuality} == {"known", "inferred", "unknown"}
    assert TimestampQuality("unknown") is TimestampQuality.UNKNOWN

    with pytest.raises(ValueError):
        TimestampQuality("assumed")


def test_utc_timestamp_is_frozen_slotted_and_hashable() -> None:
    timestamp = UtcTimestamp(datetime(2026, 8, 5, 12, 0, tzinfo=UTC))

    assert hash(timestamp) == hash(UtcTimestamp(datetime(2026, 8, 5, 12, 0, tzinfo=UTC)))
    assert not hasattr(timestamp, "__dict__")
    with pytest.raises((FrozenInstanceError, AttributeError)):
        timestamp.value = datetime(2026, 8, 6, tzinfo=UTC)  # type: ignore[misc]
