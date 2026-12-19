"""Contract tests for generic data persistence and source-adapter ports."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast, get_type_hints

import pytest

from ai_trading_lab.application.ports.data import (
    ContentAddressedByteStore,
    ImmutableDataSnapshotStore,
    NormalizedObservationStore,
    ObservationConflictStore,
    RawArtifactMetadataStore,
)
from ai_trading_lab.application.ports.sources import (
    CapturedRawContent,
    SourceAdapter,
    SourceCaptureRequest,
)
from ai_trading_lab.domain.data import (
    Availability,
    ConflictStatus,
    ContentIdentity,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    NormalizedObservation,
    NormalizedProvenance,
    ObservationConflict,
    ObservationConflictEvidence,
    PointInTimeQuery,
    QualityAssessment,
    QualityStatus,
    RawArtifact,
    RawArtifactReference,
    RevisionCollection,
    RevisionConflictKind,
    RevisionKind,
    RevisionMetadata,
    SourceReference,
    TimestampFact,
    select_observations_at,
)
from ai_trading_lab.domain.identifiers import (
    ConflictId,
    DataSnapshotId,
    InstrumentId,
    NormalizedObservationId,
    ObservationLineageId,
    ProvenanceId,
    RawArtifactId,
    SourceId,
    VersionRef,
)
from ai_trading_lab.domain.relationships import SecurityEndpoint
from ai_trading_lab.domain.snapshots import ImmutableDataSnapshot, build_immutable_snapshot
from ai_trading_lab.domain.temporal import (
    EffectiveTimeRange,
    TimestampQuality,
    TimestampRole,
    UtcTimestamp,
)


class FakeByteStore:
    """Minimal structural implementation for the content-addressed byte-store contract."""

    def put(self, content: bytes) -> ContentIdentity:
        return ContentIdentity.from_bytes(content)

    def get(self, content: ContentIdentity) -> bytes:
        del content
        return b"fixture"


class FakeRawArtifactMetadataStore:
    """Minimal structural implementation for immutable raw-artifact metadata."""

    def append(self, artifact: RawArtifact) -> None:
        del artifact

    def get(self, artifact_id: RawArtifactId) -> RawArtifact | None:
        del artifact_id
        return None

    def find_by_content_identity(self, content: ContentIdentity) -> Sequence[RawArtifact]:
        del content
        return ()


class FakeObservationStore:
    """Minimal structural implementation for immutable normalized observations."""

    def append(self, observation: NormalizedObservation) -> None:
        del observation

    def get(
        self,
        lineage_id: ObservationLineageId,
        observation_id: NormalizedObservationId,
        version_id: VersionRef,
    ) -> NormalizedObservation | None:
        del lineage_id, observation_id, version_id
        return None

    def query(self, cutoffs: KnowledgeCutoffs) -> Sequence[NormalizedObservation]:
        del cutoffs
        return ()


class FakeObservationConflictStore:
    """Minimal structural implementation for complete immutable conflict-status histories."""

    def append(self, conflict: ObservationConflict) -> None:
        del conflict

    def query(self, cutoffs: KnowledgeCutoffs) -> Sequence[ObservationConflict]:
        del cutoffs
        return ()


class FakeSnapshotStore:
    """Minimal structural implementation for immutable data snapshots."""

    def append(self, snapshot: ImmutableDataSnapshot) -> None:
        del snapshot

    def get(self, snapshot_id: DataSnapshotId) -> ImmutableDataSnapshot | None:
        del snapshot_id
        return None


class FakeSourceAdapter:
    """Minimal structural implementation without provider, credentials, or network behavior."""

    def capture(self, request: SourceCaptureRequest) -> tuple[CapturedRawContent, ...]:
        del request
        return ()


def _accept_byte_store(store: ContentAddressedByteStore) -> ContentAddressedByteStore:
    return store


def _accept_raw_store(store: RawArtifactMetadataStore) -> RawArtifactMetadataStore:
    return store


def _accept_observation_store(store: NormalizedObservationStore) -> NormalizedObservationStore:
    return store


def _accept_observation_conflict_store(
    store: ObservationConflictStore,
) -> ObservationConflictStore:
    return store


def _accept_snapshot_store(store: ImmutableDataSnapshotStore) -> ImmutableDataSnapshotStore:
    return store


def _accept_source_adapter(adapter: SourceAdapter) -> SourceAdapter:
    return adapter


def _public_operations(protocol: type[object]) -> set[str]:
    return {
        name
        for name, value in vars(protocol).items()
        if not name.startswith("_") and callable(value)
    }


def _timestamp(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 5, hour, tzinfo=UTC))


def _contract_observation(
    identifier: str,
    version: str = "v1",
    kind: RevisionKind = RevisionKind.ORIGINAL,
    predecessor: str | None = None,
    *,
    observation_id: str | None = None,
    lineage_id: str = "lineage-1",
    effective_time: EffectiveTimeRange | None = None,
    available_hour: int = 10,
) -> NormalizedObservation:
    return NormalizedObservation(
        NormalizedObservationId(observation_id or identifier),
        ObservationLineageId(lineage_id),
        "generic-record",
        NormalizedProvenance(
            ProvenanceId(f"provenance-{identifier}"),
            (
                RawArtifactReference(
                    RawArtifactId(f"raw-{identifier}"),
                    ContentIdentity.from_bytes(identifier.encode()),
                    Availability(
                        _timestamp(available_hour),
                        TimestampQuality.KNOWN,
                        _timestamp(available_hour + 1),
                    ),
                    _timestamp(available_hour + 1),
                ),
            ),
            VersionRef("schema-v1"),
            VersionRef("serialization-v1"),
            VersionRef("normalizer-v1"),
        ),
        KnowledgeTimeline(
            Availability(
                _timestamp(available_hour),
                TimestampQuality.KNOWN,
                _timestamp(available_hour + 1),
            ),
            _timestamp(available_hour + 2),
            _timestamp(available_hour + 3),
        ),
        effective_time or EffectiveTimeRange(_timestamp(9), _timestamp(17)),
        RevisionMetadata(
            kind,
            VersionRef(version),
            VersionRef(predecessor) if predecessor is not None else None,
            _timestamp(available_hour),
        ),
        QualityAssessment(QualityStatus.ACCEPTED),
    )


def _contract_conflict(
    observations: tuple[NormalizedObservation, ...],
    *,
    status: ConflictStatus,
    version: str,
    kind: RevisionKind,
    predecessor: str | None,
    available_hour: int,
) -> ObservationConflict:
    return ObservationConflict(
        ConflictId("conflict-1"),
        tuple(ObservationConflictEvidence.from_observation(value) for value in observations),
        status,
        "Source disagreement remains preserved.",
        KnowledgeTimeline(
            Availability(
                _timestamp(available_hour),
                TimestampQuality.KNOWN,
                _timestamp(available_hour + 1),
            ),
            _timestamp(available_hour + 2),
            _timestamp(available_hour + 3),
        ),
        RevisionMetadata(
            kind,
            VersionRef(version),
            VersionRef(predecessor) if predecessor is not None else None,
            _timestamp(available_hour),
        ),
        (InstrumentId("instrument-1"),),
        "Conflict resolved." if status is ConflictStatus.RESOLVED else None,
    )


def test_generic_data_ports_are_structural_and_remain_narrow() -> None:
    assert isinstance(_accept_byte_store(FakeByteStore()), ContentAddressedByteStore)
    assert isinstance(_accept_raw_store(FakeRawArtifactMetadataStore()), RawArtifactMetadataStore)
    assert isinstance(_accept_observation_store(FakeObservationStore()), NormalizedObservationStore)
    assert isinstance(
        _accept_observation_conflict_store(FakeObservationConflictStore()),
        ObservationConflictStore,
    )
    assert isinstance(_accept_snapshot_store(FakeSnapshotStore()), ImmutableDataSnapshotStore)
    assert isinstance(_accept_source_adapter(FakeSourceAdapter()), SourceAdapter)

    assert _public_operations(ContentAddressedByteStore) == {"get", "put"}
    assert _public_operations(RawArtifactMetadataStore) == {
        "append",
        "find_by_content_identity",
        "get",
    }
    assert _public_operations(NormalizedObservationStore) == {"append", "get", "query"}
    assert _public_operations(ObservationConflictStore) == {"append", "query"}
    assert _public_operations(ImmutableDataSnapshotStore) == {"append", "get"}
    assert _public_operations(SourceAdapter) == {"capture"}


def test_data_port_annotations_use_domain_types_without_adapter_leakage() -> None:
    assert get_type_hints(ContentAddressedByteStore.put) == {
        "content": bytes,
        "return": ContentIdentity,
    }
    assert get_type_hints(ContentAddressedByteStore.get) == {
        "content": ContentIdentity,
        "return": bytes,
    }
    assert get_type_hints(RawArtifactMetadataStore.get) == {
        "artifact_id": RawArtifactId,
        "return": RawArtifact | None,
    }
    assert get_type_hints(NormalizedObservationStore.get) == {
        "lineage_id": ObservationLineageId,
        "observation_id": NormalizedObservationId,
        "version_id": VersionRef,
        "return": NormalizedObservation | None,
    }
    assert get_type_hints(NormalizedObservationStore.query) == {
        "cutoffs": KnowledgeCutoffs,
        "return": Sequence[NormalizedObservation],
    }
    assert get_type_hints(ObservationConflictStore.query) == {
        "cutoffs": KnowledgeCutoffs,
        "return": Sequence[ObservationConflict],
    }
    assert get_type_hints(ImmutableDataSnapshotStore.get) == {
        "snapshot_id": DataSnapshotId,
        "return": ImmutableDataSnapshot | None,
    }
    assert get_type_hints(SourceAdapter.capture) == {
        "request": SourceCaptureRequest,
        "return": tuple[CapturedRawContent, ...],
    }


def test_observation_store_retains_non_effective_versions_for_domain_topology_selection() -> None:
    original = _contract_observation(
        "observation-original",
        "v1",
        RevisionKind.ORIGINAL,
        None,
        effective_time=EffectiveTimeRange(_timestamp(9), _timestamp(12)),
    )
    branch_a = _contract_observation(
        "observation-branch-a",
        "v2",
        RevisionKind.CORRECTION,
        "v1",
        effective_time=EffectiveTimeRange(_timestamp(14), _timestamp(16)),
    )
    branch_b = _contract_observation(
        "observation-branch-b",
        "v3",
        RevisionKind.RESTATEMENT,
        "v1",
        effective_time=EffectiveTimeRange(_timestamp(14), _timestamp(16)),
    )
    stored = (original, branch_a, branch_b)

    class KnowledgeVisibleStore(FakeObservationStore):
        def query(self, cutoffs: KnowledgeCutoffs) -> Sequence[NormalizedObservation]:
            return tuple(
                version
                for version in stored
                if cutoffs.includes(version.knowledge, version.revision)
            )

    cutoffs = KnowledgeCutoffs(
        _timestamp(13), _timestamp(13), _timestamp(13), _timestamp(13), _timestamp(13)
    )
    query = PointInTimeQuery(cutoffs, _timestamp(10))
    port_versions = tuple(KnowledgeVisibleStore().query(cutoffs))
    selection = select_observations_at(port_versions, query)

    assert port_versions == stored
    assert selection.observations == ()
    assert len(selection.unresolved_conflicts) == 1
    assert selection.unresolved_conflicts[0].kind is RevisionConflictKind.BRANCH


def test_observation_store_get_uses_exact_lineage_observation_and_version_identity() -> None:
    original = _contract_observation(
        "original", observation_id="observation-reused", lineage_id="lineage-1"
    )
    correction = _contract_observation(
        "correction",
        "v2",
        RevisionKind.CORRECTION,
        "v1",
        observation_id="observation-reused",
        lineage_id="lineage-1",
        available_hour=14,
    )
    other_lineage = _contract_observation(
        "other-lineage", observation_id="observation-reused", lineage_id="lineage-2"
    )
    stored = (original, correction, other_lineage)

    class ExactVersionStore(FakeObservationStore):
        def get(
            self,
            lineage_id: ObservationLineageId,
            observation_id: NormalizedObservationId,
            version_id: VersionRef,
        ) -> NormalizedObservation | None:
            return next(
                (
                    observation
                    for observation in stored
                    if observation.lineage_id == lineage_id
                    and observation.observation_id == observation_id
                    and observation.revision.version_id == version_id
                ),
                None,
            )

    store = ExactVersionStore()

    assert (
        store.get(
            ObservationLineageId("lineage-1"),
            NormalizedObservationId("observation-reused"),
            VersionRef("v1"),
        )
        is original
    )
    assert (
        store.get(
            ObservationLineageId("lineage-1"),
            NormalizedObservationId("observation-reused"),
            VersionRef("v2"),
        )
        is correction
    )
    assert (
        store.get(
            ObservationLineageId("lineage-2"),
            NormalizedObservationId("observation-reused"),
            VersionRef("v1"),
        )
        is other_lineage
    )
    assert (
        store.get(
            ObservationLineageId("lineage-2"),
            NormalizedObservationId("observation-reused"),
            VersionRef("v2"),
        )
        is None
    )


def test_complete_conflict_history_port_flows_resolved_status_into_snapshot_workflow() -> None:
    first = _contract_observation("first", lineage_id="lineage-first")
    second = _contract_observation("second", lineage_id="lineage-second")
    unresolved = _contract_conflict(
        (first, second),
        status=ConflictStatus.UNRESOLVED,
        version="conflict-v1",
        kind=RevisionKind.ORIGINAL,
        predecessor=None,
        available_hour=10,
    )
    resolved = _contract_conflict(
        (first, second),
        status=ConflictStatus.RESOLVED,
        version="conflict-v2",
        kind=RevisionKind.CORRECTION,
        predecessor="conflict-v1",
        available_hour=14,
    )
    stored = (unresolved, resolved)

    class CompleteConflictHistoryStore(FakeObservationConflictStore):
        def query(self, cutoffs: KnowledgeCutoffs) -> Sequence[ObservationConflict]:
            return tuple(
                version
                for version in stored
                if cutoffs.includes(version.knowledge, version.revision)
            )

    cutoffs = KnowledgeCutoffs(
        _timestamp(17), _timestamp(17), _timestamp(17), _timestamp(17), _timestamp(17)
    )
    query = PointInTimeQuery(cutoffs, _timestamp(10))
    conflict_history = tuple(CompleteConflictHistoryStore().query(cutoffs))
    collections = (
        RevisionCollection(first.lineage_id, (first,)),
        RevisionCollection(second.lineage_id, (second,)),
    )
    snapshot = build_immutable_snapshot(
        DataSnapshotId("snapshot-resolved-port-history"),
        VersionRef("data-v1"),
        query,
        collections,
        _timestamp(18),
        manifest_version=VersionRef("snapshot-manifest-v1"),
        observation_conflict_versions=conflict_history,
    )

    assert conflict_history == stored
    assert snapshot.observation_conflicts == ()
    assert {member.observation_id for member in snapshot.members} == {
        first.observation_id,
        second.observation_id,
    }
    with pytest.raises(TypeError, match="observation_conflict_versions"):
        cast(Any, build_immutable_snapshot)(
            DataSnapshotId("snapshot-missing-conflict-history"),
            VersionRef("data-v1"),
            query,
            collections,
            _timestamp(18),
            manifest_version=VersionRef("snapshot-manifest-v1"),
        )


def test_source_capture_contract_accepts_only_approved_endpoint_types() -> None:
    endpoint = SecurityEndpoint(InstrumentId("instrument-1"))
    request = SourceCaptureRequest(
        endpoint=endpoint,
        requested_at=UtcTimestamp(datetime(2026, 8, 5, 12, tzinfo=UTC)),
    )
    capture = CapturedRawContent(
        source=SourceReference(SourceId("fixture-source"), "fixture:item"),
        content=b"fixture",
        availability=Availability(
            UtcTimestamp(datetime(2026, 8, 5, 10, tzinfo=UTC)),
            TimestampQuality.KNOWN,
            UtcTimestamp(datetime(2026, 8, 5, 11, tzinfo=UTC)),
        ),
        quality=QualityAssessment(QualityStatus.ACCEPTED),
    )

    assert request.endpoint is endpoint
    assert capture.content == b"fixture"


def test_source_capture_rejects_duplicate_and_local_timestamp_roles() -> None:
    source = SourceReference(SourceId("fixture-source"), "fixture:item")
    availability = Availability(
        UtcTimestamp(datetime(2026, 8, 5, 10, tzinfo=UTC)),
        TimestampQuality.KNOWN,
        UtcTimestamp(datetime(2026, 8, 5, 11, tzinfo=UTC)),
    )
    published = TimestampFact(
        TimestampRole.SOURCE_PUBLISHED_AT,
        UtcTimestamp(datetime(2026, 8, 5, 9, tzinfo=UTC)),
        TimestampQuality.KNOWN,
    )

    with pytest.raises(ValueError, match="repeat"):
        CapturedRawContent(
            source,
            b"fixture",
            availability,
            QualityAssessment(QualityStatus.ACCEPTED),
            (published, published),
        )
    for role in (
        TimestampRole.AVAILABLE_AT,
        TimestampRole.INGESTED_AT,
        TimestampRole.PARSED_AT,
        TimestampRole.ALERTED_AT,
        TimestampRole.RECORDED_AT,
        TimestampRole.DECISION_AT,
    ):
        local_timestamp = TimestampFact(
            role,
            UtcTimestamp(datetime(2026, 8, 5, 12, tzinfo=UTC)),
            TimestampQuality.KNOWN,
        )
        with pytest.raises(ValueError, match="local pipeline roles"):
            CapturedRawContent(
                source,
                b"fixture",
                availability,
                QualityAssessment(QualityStatus.ACCEPTED),
                (local_timestamp,),
            )
