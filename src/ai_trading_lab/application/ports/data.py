"""Application-owned ports for generic raw bytes and immutable data metadata."""

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from ai_trading_lab.domain.data import (
    ContentIdentity,
    KnowledgeCutoffs,
    NormalizedObservation,
    ObservationConflict,
    RawArtifact,
)
from ai_trading_lab.domain.identifiers import (
    DataSnapshotId,
    NormalizedObservationId,
    ObservationLineageId,
    RawArtifactId,
    VersionRef,
)
from ai_trading_lab.domain.snapshots import ImmutableDataSnapshot


@runtime_checkable
class ContentAddressedByteStore(Protocol):
    """Store immutable raw bytes by their validated content hash, without metadata persistence."""

    def put(self, content: bytes) -> ContentIdentity:
        """Persist *content* when absent and return its SHA-256 identity and byte length."""
        ...

    def get(self, content: ContentIdentity) -> bytes:
        """Return bytes only after verifying both their SHA-256 digest and expected byte length."""
        ...


@runtime_checkable
class RawArtifactMetadataStore(Protocol):
    """Append and retrieve immutable raw-artifact metadata outside the byte store."""

    def append(self, artifact: RawArtifact) -> None:
        """Persist immutable metadata for an already captured raw artifact."""
        ...

    def get(self, artifact_id: RawArtifactId) -> RawArtifact | None:
        """Return metadata for *artifact_id*, or None when absent."""
        ...

    def find_by_content_identity(self, content: ContentIdentity) -> Sequence[RawArtifact]:
        """Return all metadata records sharing an exact byte-level content identity."""
        ...


@runtime_checkable
class NormalizedObservationStore(Protocol):
    """Append versions and retrieve complete histories under five knowledge cutoffs."""

    def append(self, observation: NormalizedObservation) -> None:
        """Persist a new normalized version without overwriting its predecessors."""
        ...

    def get(
        self,
        lineage_id: ObservationLineageId,
        observation_id: NormalizedObservationId,
        version_id: VersionRef,
    ) -> NormalizedObservation | None:
        """Return the exact lineage, observation, and version triple, or None when absent."""
        ...

    def query(self, cutoffs: KnowledgeCutoffs) -> Sequence[NormalizedObservation]:
        """Return every knowledge-visible version without economic or topology filtering.

        Adapters must preserve all versions satisfying the five independent knowledge cutoffs.
        Callers pass the complete result to domain selectors, which validate revision topology
        before applying economic-effective time.
        """
        ...


@runtime_checkable
class ObservationConflictStore(Protocol):
    """Append conflict-status versions and retrieve complete knowledge-visible histories."""

    def append(self, conflict: ObservationConflict) -> None:
        """Persist one immutable conflict-status version without overwriting its history."""
        ...

    def query(self, cutoffs: KnowledgeCutoffs) -> Sequence[ObservationConflict]:
        """Return every status version satisfying all five knowledge cutoffs.

        Adapters must not select a current status or omit resolved history. Callers pass complete
        histories to the snapshot domain workflow for topology and status selection.
        """
        ...


@runtime_checkable
class ImmutableDataSnapshotStore(Protocol):
    """Persist immutable snapshots without update or deletion operations."""

    def append(self, snapshot: ImmutableDataSnapshot) -> None:
        """Persist an immutable snapshot manifest."""
        ...

    def get(self, snapshot_id: DataSnapshotId) -> ImmutableDataSnapshot | None:
        """Return a snapshot manifest, or None when absent."""
        ...
