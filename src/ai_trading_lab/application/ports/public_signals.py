"""Application-owned ports for public-signal acquisition and append-only metadata."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol, runtime_checkable

from ai_trading_lab.domain.data import KnowledgeCutoffs, SourceReference
from ai_trading_lab.domain.identifiers import (
    DisclosureLineageId,
    EarningsCalendarLineageId,
    EstimateLineageId,
    SourceId,
)
from ai_trading_lab.domain.public_signals import (
    DisclosureDocument,
    EarningsCalendarEntry,
    EstimateVersion,
    PublicSignalBatch,
    PublicSourceKind,
)
from ai_trading_lab.domain.temporal import UtcTimestamp


class AcquisitionState(StrEnum):
    """Observable source state; M4 adapters are disabled unless explicitly replaced later."""

    DISABLED = "disabled"
    CAPTURED = "captured"
    RATE_LIMITED = "rate_limited"


@dataclass(frozen=True, slots=True)
class PublicSignalAcquisitionRequest:
    """A bounded one-shot request; it is not a scheduler, account, or execution command."""

    source: SourceReference
    source_kind: PublicSourceKind
    requested_at: UtcTimestamp

    def __post_init__(self) -> None:
        if not isinstance(self.source, SourceReference):
            raise TypeError("source must be a SourceReference")
        if not isinstance(self.source_kind, PublicSourceKind):
            raise TypeError("source_kind must be a PublicSourceKind")
        if not isinstance(self.requested_at, UtcTimestamp):
            raise TypeError("requested_at must be a UtcTimestamp")


@dataclass(frozen=True, slots=True)
class PublicSignalAcquisitionResult:
    """An inert source result; source content cannot become an order or recommendation here."""

    source_id: SourceId
    source_kind: PublicSourceKind
    state: AcquisitionState
    batch: PublicSignalBatch = field(default_factory=PublicSignalBatch)
    retry_at: UtcTimestamp | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.source_id, SourceId):
            raise TypeError("source_id must be a SourceId")
        if not isinstance(self.source_kind, PublicSourceKind):
            raise TypeError("source_kind must be a PublicSourceKind")
        if not isinstance(self.state, AcquisitionState):
            raise TypeError("state must be an AcquisitionState")
        if not isinstance(self.batch, PublicSignalBatch):
            raise TypeError("batch must be a PublicSignalBatch")
        if self.retry_at is not None and not isinstance(self.retry_at, UtcTimestamp):
            raise TypeError("retry_at must be a UtcTimestamp or None")
        if self.state is AcquisitionState.DISABLED and self.batch != PublicSignalBatch():
            raise ValueError("a disabled source must return an empty acquisition batch")
        if self.state is AcquisitionState.CAPTURED and self.retry_at is not None:
            raise ValueError("a captured result must not schedule a retry")
        if self.state is AcquisitionState.RATE_LIMITED and self.retry_at is None:
            raise ValueError("a rate-limited result must expose an explicit retry_at")
        if self.state is AcquisitionState.RATE_LIMITED and self.batch != PublicSignalBatch():
            raise ValueError("a rate-limited result must not contain a captured acquisition batch")


@runtime_checkable
class PublicSignalAcquisitionAdapter(Protocol):
    """Replaceable external boundary for one one-shot public-source acquisition attempt."""

    def acquire(self, request: PublicSignalAcquisitionRequest) -> PublicSignalAcquisitionResult:
        """Capture untrusted source evidence only; no parsing-to-decision or execution behavior."""
        ...


@runtime_checkable
class PublicSignalMetadataStore(Protocol):
    """Append immutable public-signal metadata and return complete visible revision histories."""

    def append(self, batch: PublicSignalBatch) -> None:
        """Record a batch once without mutating an earlier envelope or version."""
        ...

    def estimate_versions(
        self, lineage_id: EstimateLineageId, cutoffs: KnowledgeCutoffs
    ) -> tuple[EstimateVersion, ...]:
        """Return every visible immutable version; never select or re-query a latest estimate."""
        ...

    def calendar_entries(
        self, lineage_id: EarningsCalendarLineageId, cutoffs: KnowledgeCutoffs
    ) -> tuple[EarningsCalendarEntry, ...]:
        """Return every visible revision; domain selection preserves topology conflicts."""
        ...

    def disclosure_versions(
        self, lineage_id: DisclosureLineageId, cutoffs: KnowledgeCutoffs
    ) -> tuple[DisclosureDocument, ...]:
        """Return every visible revision; domain selection preserves topology conflicts."""
        ...
