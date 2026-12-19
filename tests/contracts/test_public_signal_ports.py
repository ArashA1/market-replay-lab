"""Structural contracts for M4 public-signal ports."""

from __future__ import annotations

from datetime import UTC, datetime

from ai_trading_lab.application.ports.public_signals import (
    AcquisitionState,
    PublicSignalAcquisitionAdapter,
    PublicSignalAcquisitionRequest,
    PublicSignalAcquisitionResult,
    PublicSignalMetadataStore,
)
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


class FakePublicSignalAdapter:
    def acquire(self, request: PublicSignalAcquisitionRequest) -> PublicSignalAcquisitionResult:
        return PublicSignalAcquisitionResult(
            request.source.source_id,
            request.source_kind,
            AcquisitionState.DISABLED,
        )


class FakeMetadataStore:
    def append(self, batch: PublicSignalBatch) -> None:
        del batch

    def estimate_versions(
        self, lineage_id: EstimateLineageId, cutoffs: KnowledgeCutoffs
    ) -> tuple[EstimateVersion, ...]:
        del lineage_id, cutoffs
        return ()

    def calendar_entries(
        self, lineage_id: EarningsCalendarLineageId, cutoffs: KnowledgeCutoffs
    ) -> tuple[EarningsCalendarEntry, ...]:
        del lineage_id, cutoffs
        return ()

    def disclosure_versions(
        self, lineage_id: DisclosureLineageId, cutoffs: KnowledgeCutoffs
    ) -> tuple[DisclosureDocument, ...]:
        del lineage_id, cutoffs
        return ()


def _accept_adapter(adapter: PublicSignalAcquisitionAdapter) -> PublicSignalAcquisitionAdapter:
    return adapter


def _accept_store(store: PublicSignalMetadataStore) -> PublicSignalMetadataStore:
    return store


def test_m4_ports_are_runtime_checkable_and_narrow() -> None:
    assert _accept_adapter(FakePublicSignalAdapter())
    assert _accept_store(FakeMetadataStore())
    request = PublicSignalAcquisitionRequest(
        SourceReference(SourceId("sec-edgar"), "https://www.sec.gov/Archives/fixture"),
        PublicSourceKind.SEC_EDGAR,
        UtcTimestamp(datetime(2026, 8, 7, tzinfo=UTC)),
    )
    assert request.source_kind is PublicSourceKind.SEC_EDGAR
    assert {name for name in vars(PublicSignalMetadataStore) if not name.startswith("_")} == {
        "append",
        "calendar_entries",
        "disclosure_versions",
        "estimate_versions",
    }
