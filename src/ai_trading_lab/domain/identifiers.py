"""Strongly typed identifiers and version references."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class _NonEmptyText:
    """Immutable text that rejects ambiguous whitespace and empty values."""

    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.value, str):
            raise TypeError("value must be a string")
        if not self.value:
            raise ValueError("value must not be empty")
        if self.value != self.value.strip():
            raise ValueError("value must not contain surrounding whitespace")

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class InstrumentId(_NonEmptyText):
    """Stable internal security identity, independent of listings and symbols."""


@dataclass(frozen=True, slots=True)
class IssuerId(_NonEmptyText):
    """Stable internal identifier for an instrument issuer."""


@dataclass(frozen=True, slots=True)
class ListingId(_NonEmptyText):
    """Stable internal identifier for a security listing."""


@dataclass(frozen=True, slots=True)
class VenueId(_NonEmptyText):
    """Stable internal identifier for a trading or listing venue."""


@dataclass(frozen=True, slots=True)
class SourceId(_NonEmptyText):
    """Stable identity for a generic source adapter or source system."""


@dataclass(frozen=True, slots=True)
class RawArtifactId(_NonEmptyText):
    """Stable internal identifier for immutable raw-artifact metadata."""


@dataclass(frozen=True, slots=True)
class PublicDocumentId(_NonEmptyText):
    """Stable internal identifier for one acquired public document envelope."""


@dataclass(frozen=True, slots=True)
class EarningsCalendarEntryId(_NonEmptyText):
    """Stable immutable-record identity for one earnings-calendar revision."""


@dataclass(frozen=True, slots=True)
class EarningsCalendarLineageId(_NonEmptyText):
    """Stable identity shared by every revision of one earnings-calendar event."""


@dataclass(frozen=True, slots=True)
class EstimateLineageId(_NonEmptyText):
    """Stable identity shared by every immutable version of one estimate."""


@dataclass(frozen=True, slots=True)
class ReleaseFamilyId(_NonEmptyText):
    """Stable identity grouping syndicated or corrected copies of one release."""


@dataclass(frozen=True, slots=True)
class DisclosureDocumentId(_NonEmptyText):
    """Stable immutable-record identifier for one filing or public-disclosure revision."""


@dataclass(frozen=True, slots=True)
class DisclosureLineageId(_NonEmptyText):
    """Stable identity shared by every revision of one public disclosure."""


@dataclass(frozen=True, slots=True)
class NormalizedObservationId(_NonEmptyText):
    """Stable internal identifier for a versioned normalized observation."""


@dataclass(frozen=True, slots=True)
class ObservationLineageId(_NonEmptyText):
    """Stable identity shared by every immutable version of one logical observation."""


@dataclass(frozen=True, slots=True)
class UniverseMembershipLineageId(_NonEmptyText):
    """Stable identity shared by every immutable version of one universe membership."""


@dataclass(frozen=True, slots=True)
class IdentityAssignmentId(_NonEmptyText):
    """Stable identity shared by every immutable version of an identity assignment."""


@dataclass(frozen=True, slots=True)
class ConflictId(_NonEmptyText):
    """Stable internal identifier for a preserved observation conflict."""


@dataclass(frozen=True, slots=True)
class RelationshipId(_NonEmptyText):
    """Stable internal identifier for a typed relationship record."""


@dataclass(frozen=True, slots=True)
class StrategyId(_NonEmptyText):
    """Stable internal identifier for a strategy definition."""


@dataclass(frozen=True, slots=True)
class ExperimentId(_NonEmptyText):
    """Stable internal identifier for a research experiment."""


@dataclass(frozen=True, slots=True)
class DataSnapshotId(_NonEmptyText):
    """Stable internal identifier for an immutable data snapshot reference."""


@dataclass(frozen=True, slots=True)
class RecommendationId(_NonEmptyText):
    """Stable internal identifier for a research recommendation."""


@dataclass(frozen=True, slots=True)
class TradeProposalId(_NonEmptyText):
    """Stable internal identifier for a non-executable trade proposal."""


@dataclass(frozen=True, slots=True)
class EvidenceId(_NonEmptyText):
    """Stable internal identifier for an evidence reference."""


@dataclass(frozen=True, slots=True)
class ProvenanceId(_NonEmptyText):
    """Stable internal identifier for a provenance reference."""


@dataclass(frozen=True, slots=True)
class JournalEntryId(_NonEmptyText):
    """Stable internal identifier for an immutable journal entry."""


@dataclass(frozen=True, slots=True)
class VersionRef(_NonEmptyText):
    """Opaque, explicit reference to a versioned artifact or methodology."""


@dataclass(frozen=True, slots=True)
class EarningsFactId(_NonEmptyText):
    """Stable immutable-record identity for one normalized earnings fact revision."""


@dataclass(frozen=True, slots=True)
class EarningsFactLineageId(_NonEmptyText):
    """Stable identity shared by every revision of one normalized earnings fact."""


@dataclass(frozen=True, slots=True)
class ResearchCandidateId(_NonEmptyText):
    """Stable identity for a deterministic research candidate, never an order identity."""


@dataclass(frozen=True, slots=True)
class RankingPolicyId(_NonEmptyText):
    """Stable identity for a versioned deterministic candidate-ranking policy."""
