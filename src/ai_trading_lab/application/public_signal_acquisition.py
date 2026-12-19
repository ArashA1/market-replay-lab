"""One-shot public-signal acquisition use case with no scheduling or decision authority."""

from __future__ import annotations

from dataclasses import dataclass

from ai_trading_lab.application.ports.data import ContentAddressedByteStore
from ai_trading_lab.application.ports.public_signals import (
    AcquisitionState,
    PublicSignalAcquisitionAdapter,
    PublicSignalAcquisitionRequest,
    PublicSignalAcquisitionResult,
    PublicSignalMetadataStore,
)


@dataclass(frozen=True, slots=True)
class AcquireAndRecordPublicSignals:
    """Call one replaceable adapter once and append captured evidence without interpretation."""

    metadata_store: PublicSignalMetadataStore
    raw_content_store: ContentAddressedByteStore

    def __post_init__(self) -> None:
        if not isinstance(self.metadata_store, PublicSignalMetadataStore):
            raise TypeError("metadata_store must implement PublicSignalMetadataStore")
        if not isinstance(self.raw_content_store, ContentAddressedByteStore):
            raise TypeError("raw_content_store must implement ContentAddressedByteStore")

    def execute(
        self,
        adapter: PublicSignalAcquisitionAdapter,
        request: PublicSignalAcquisitionRequest,
    ) -> PublicSignalAcquisitionResult:
        """Run a one-shot acquisition; disabled/rate-limited sources leave no fake capture."""
        if not isinstance(adapter, PublicSignalAcquisitionAdapter):
            raise TypeError("adapter must implement PublicSignalAcquisitionAdapter")
        if not isinstance(request, PublicSignalAcquisitionRequest):
            raise TypeError("request must be a PublicSignalAcquisitionRequest")
        result = adapter.acquire(request)
        if not isinstance(result, PublicSignalAcquisitionResult):
            raise TypeError("adapter must return PublicSignalAcquisitionResult")
        if (
            result.source_id != request.source.source_id
            or result.source_kind != request.source_kind
        ):
            raise ValueError("adapter result must match the requested source identity and kind")
        if result.state is AcquisitionState.CAPTURED:
            for document in result.batch.documents:
                if (
                    document.artifact.source.source_id != request.source.source_id
                    or document.source_kind != request.source_kind
                ):
                    raise ValueError(
                        "captured document envelopes must match the requested source identity and kind"
                    )
            for document in result.batch.documents:
                if document.raw_bytes is not None:
                    identity = self.raw_content_store.put(document.raw_bytes)
                    if identity != document.artifact.content:
                        raise ValueError("raw content store returned a mismatched content identity")
            self.metadata_store.append(result.batch)
        return result
