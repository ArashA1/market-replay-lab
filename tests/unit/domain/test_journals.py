"""Tests for immutable, typed journal references."""

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime

import pytest

from ai_trading_lab.domain.identifiers import (
    ExperimentId,
    JournalEntryId,
    RecommendationId,
    TradeProposalId,
)
from ai_trading_lab.domain.journals import JournalEntry, JournalEventKind
from ai_trading_lab.domain.temporal import UtcTimestamp


def _timestamp(hour: int) -> UtcTimestamp:
    return UtcTimestamp(value=datetime(2026, 8, 5, hour, tzinfo=UTC))


def _entry(
    *,
    event_kind: JournalEventKind = JournalEventKind.EXPERIMENT,
    subject_id: ExperimentId | RecommendationId | TradeProposalId | None = None,
    occurred_at: UtcTimestamp | None = None,
    recorded_at: UtcTimestamp | None = None,
) -> JournalEntry:
    actual_subject = subject_id or ExperimentId(value="experiment-1")
    return JournalEntry(
        id=JournalEntryId(value="journal-entry-1"),
        event_kind=event_kind,
        subject_id=actual_subject,
        occurred_at=occurred_at or _timestamp(12),
        recorded_at=recorded_at or _timestamp(13),
    )


def _attempt_mutation(instance: object, attribute: str, value: object) -> None:
    setattr(instance, attribute, value)


@pytest.mark.parametrize(
    ("event_kind", "subject_id"),
    [
        (JournalEventKind.EXPERIMENT, ExperimentId(value="experiment-1")),
        (JournalEventKind.RECOMMENDATION, RecommendationId(value="recommendation-1")),
        (JournalEventKind.ABSTENTION, RecommendationId(value="recommendation-2")),
        (JournalEventKind.TRADE_PROPOSAL, TradeProposalId(value="proposal-1")),
    ],
)
def test_journal_event_kinds_accept_only_their_typed_subject(
    event_kind: JournalEventKind,
    subject_id: ExperimentId | RecommendationId | TradeProposalId,
) -> None:
    entry = _entry(event_kind=event_kind, subject_id=subject_id)

    assert entry.event_kind is event_kind
    assert entry.subject_id == subject_id


@pytest.mark.parametrize(
    ("event_kind", "wrong_subject"),
    [
        (JournalEventKind.EXPERIMENT, RecommendationId(value="recommendation-1")),
        (JournalEventKind.RECOMMENDATION, ExperimentId(value="experiment-1")),
        (JournalEventKind.ABSTENTION, TradeProposalId(value="proposal-1")),
        (JournalEventKind.TRADE_PROPOSAL, RecommendationId(value="recommendation-1")),
    ],
)
def test_journal_event_kinds_reject_mismatched_subject_ids(
    event_kind: JournalEventKind,
    wrong_subject: ExperimentId | RecommendationId | TradeProposalId,
) -> None:
    with pytest.raises(TypeError, match="invalid subject ID"):
        _entry(event_kind=event_kind, subject_id=wrong_subject)


def test_journal_entry_rejects_recording_before_occurrence() -> None:
    with pytest.raises(ValueError, match="earlier"):
        _entry(occurred_at=_timestamp(13), recorded_at=_timestamp(12))


def test_journal_entry_is_frozen_slotted_and_hashable() -> None:
    entry = _entry()

    assert hash(entry) == hash(_entry())
    assert not hasattr(entry, "__dict__")
    with pytest.raises(FrozenInstanceError):
        _attempt_mutation(entry, "event_kind", JournalEventKind.ABSTENTION)


def test_unknown_journal_event_kind_is_rejected() -> None:
    with pytest.raises(ValueError):
        JournalEventKind("unknown")
