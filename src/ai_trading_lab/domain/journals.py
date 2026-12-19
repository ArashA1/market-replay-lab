"""Immutable journal events for research-domain records."""

from dataclasses import dataclass
from enum import StrEnum

from ai_trading_lab.domain.identifiers import (
    ExperimentId,
    JournalEntryId,
    RecommendationId,
    TradeProposalId,
)
from ai_trading_lab.domain.temporal import UtcTimestamp


class JournalEventKind(StrEnum):
    """Kinds of immutable research records referenced by the journal."""

    EXPERIMENT = "experiment"
    RECOMMENDATION = "recommendation"
    ABSTENTION = "abstention"
    TRADE_PROPOSAL = "trade_proposal"


JournalSubjectId = ExperimentId | RecommendationId | TradeProposalId


@dataclass(frozen=True, slots=True, kw_only=True)
class JournalEntry:
    """An append-only journal reference with distinct event and record times."""

    id: JournalEntryId
    event_kind: JournalEventKind
    subject_id: JournalSubjectId
    occurred_at: UtcTimestamp
    recorded_at: UtcTimestamp

    def __post_init__(self) -> None:
        if not isinstance(self.id, JournalEntryId):
            raise TypeError("id must be a JournalEntryId")
        if not isinstance(self.event_kind, JournalEventKind):
            raise TypeError("event_kind must be a JournalEventKind")
        if not isinstance(self.occurred_at, UtcTimestamp):
            raise TypeError("occurred_at must be a UtcTimestamp")
        if not isinstance(self.recorded_at, UtcTimestamp):
            raise TypeError("recorded_at must be a UtcTimestamp")

        expected_subject_type: type[ExperimentId] | type[RecommendationId] | type[TradeProposalId]
        if self.event_kind is JournalEventKind.EXPERIMENT:
            expected_subject_type = ExperimentId
        elif self.event_kind in {
            JournalEventKind.RECOMMENDATION,
            JournalEventKind.ABSTENTION,
        }:
            expected_subject_type = RecommendationId
        else:
            expected_subject_type = TradeProposalId
        if not isinstance(self.subject_id, expected_subject_type):
            raise TypeError(f"{self.event_kind.value} journal event has an invalid subject ID type")

        if self.recorded_at.value < self.occurred_at.value:
            raise ValueError("recorded_at must not be earlier than occurred_at")
