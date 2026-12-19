"""Tests for canonical, immutable, point-in-time snapshot manifests."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import permutations
from typing import Any, cast

import pytest

from ai_trading_lab.domain.data import (
    Availability,
    ConflictStatus,
    ContentHash,
    ContentIdentity,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    NormalizedObservation,
    NormalizedProvenance,
    ObservationConflict,
    ObservationConflictEvidence,
    PointInTimeQuery,
    QualityAssessment,
    QualityFinding,
    QualitySeverity,
    QualityStatus,
    RawArtifactReference,
    RevisionCollection,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.identifiers import (
    ConflictId,
    DataSnapshotId,
    InstrumentId,
    NormalizedObservationId,
    ObservationLineageId,
    ProvenanceId,
    RawArtifactId,
    VersionRef,
)
from ai_trading_lab.domain.snapshots import (
    ImmutableDataSnapshot,
    SnapshotMember,
    audit_observation_conflict_history,
    build_immutable_snapshot,
)
from ai_trading_lab.domain.temporal import EffectiveTimeRange, TimestampQuality, UtcTimestamp


def _timestamp(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 5, tzinfo=UTC) + timedelta(hours=hour))


def _query(cutoff_hour: int = 13) -> PointInTimeQuery:
    return PointInTimeQuery(
        KnowledgeCutoffs(
            _timestamp(cutoff_hour),
            _timestamp(cutoff_hour),
            _timestamp(cutoff_hour),
            _timestamp(cutoff_hour),
            _timestamp(cutoff_hour),
        ),
        _timestamp(10),
    )


def _provenance(identifier: str) -> NormalizedProvenance:
    return NormalizedProvenance(
        ProvenanceId(f"provenance-{identifier}"),
        (
            RawArtifactReference(
                RawArtifactId(f"raw-{identifier}"),
                ContentIdentity.from_bytes(identifier.encode()),
                Availability(_timestamp(8), TimestampQuality.KNOWN, _timestamp(10)),
                _timestamp(10),
            ),
        ),
        VersionRef("schema-v1"),
        VersionRef("serialization-v1"),
        VersionRef("normalizer-v1"),
    )


def _observation(
    identifier: str,
    *,
    lineage: str | None = None,
    version: str = "v1",
    kind: RevisionKind = RevisionKind.ORIGINAL,
    predecessor: str | None = None,
    available_hour: int = 10,
) -> NormalizedObservation:
    return NormalizedObservation(
        NormalizedObservationId(f"observation-{identifier}"),
        ObservationLineageId(lineage or f"lineage-{identifier}"),
        "generic-record",
        _provenance(identifier),
        KnowledgeTimeline(
            Availability(
                _timestamp(available_hour), TimestampQuality.KNOWN, _timestamp(available_hour + 1)
            ),
            _timestamp(available_hour + 2),
            _timestamp(available_hour + 3),
        ),
        EffectiveTimeRange(_timestamp(9), _timestamp(17)),
        RevisionMetadata(
            kind,
            VersionRef(version),
            VersionRef(predecessor) if predecessor is not None else None,
            _timestamp(available_hour),
        ),
        QualityAssessment(QualityStatus.ACCEPTED),
    )


def _snapshot(
    snapshot_id: str,
    collections: tuple[RevisionCollection, ...],
    *,
    cutoff_hour: int = 13,
    observation_conflicts: tuple[ObservationConflict, ...] = (),
) -> ImmutableDataSnapshot:
    return build_immutable_snapshot(
        DataSnapshotId(snapshot_id),
        VersionRef("data-v1"),
        _query(cutoff_hour),
        collections,
        _timestamp(max(cutoff_hour, 13) + 1),
        manifest_version=VersionRef("snapshot-manifest-v1"),
        observation_conflict_versions=observation_conflicts,
    )


def _conflict(
    conflict_id: str,
    observations: tuple[NormalizedObservation, ...],
    *,
    status: ConflictStatus = ConflictStatus.UNRESOLVED,
    version: str = "conflict-v1",
    kind: RevisionKind = RevisionKind.ORIGINAL,
    predecessor: str | None = None,
    available_hour: int = 10,
) -> ObservationConflict:
    return ObservationConflict(
        ConflictId(conflict_id),
        tuple(ObservationConflictEvidence.from_observation(value) for value in observations),
        status,
        "Source disagreement remains unresolved.",
        KnowledgeTimeline(
            Availability(
                _timestamp(available_hour), TimestampQuality.KNOWN, _timestamp(available_hour + 1)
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


def test_snapshot_manifest_is_canonical_and_order_independent() -> None:
    first = _observation("first")
    second = _observation("second")
    first_collection = RevisionCollection(first.lineage_id, (first,))
    second_collection = RevisionCollection(second.lineage_id, (second,))

    forward = _snapshot("snapshot-1", (first_collection, second_collection))
    reverse = _snapshot("snapshot-1", (second_collection, first_collection))

    assert forward.members == tuple(
        sorted(forward.members, key=lambda member: member.lineage_id.value)
    )
    assert forward.members == reverse.members
    assert forward.manifest_digest == reverse.manifest_digest
    assert forward.manifest_digest is not None


def test_snapshot_members_are_exact_immutable_version_references() -> None:
    original = _observation("original", lineage="lineage-1", version="v1")
    correction = _observation(
        "correction",
        lineage="lineage-1",
        version="v2",
        kind=RevisionKind.CORRECTION,
        predecessor="v1",
        available_hour=14,
    )
    collection = RevisionCollection(original.lineage_id, (original, correction))

    earlier = _snapshot("snapshot-before", (collection,), cutoff_hour=13)
    later = _snapshot("snapshot-after", (collection,), cutoff_hour=17)

    assert earlier.members == (SnapshotMember.from_observation(original),)
    assert later.members == (SnapshotMember.from_observation(correction),)
    assert not SnapshotMember.from_observation(correction).is_eligible(_query(17))
    assert earlier.manifest_digest != later.manifest_digest
    assert earlier.members == (SnapshotMember.from_observation(original),)


@pytest.mark.parametrize(
    ("revision_hour", "expected_error"),
    [
        (9, "revision_available_at must not be before source_available_at"),
        (14, "revision_available_at must not be after recorded_at"),
    ],
)
def test_direct_snapshot_and_conflict_evidence_enforce_revision_causality(
    revision_hour: int, expected_error: str
) -> None:
    knowledge = KnowledgeTimeline(
        Availability(_timestamp(10), TimestampQuality.KNOWN, _timestamp(11)),
        _timestamp(12),
        _timestamp(13),
    )
    revision = RevisionMetadata(
        RevisionKind.ORIGINAL,
        VersionRef("late-v1"),
        None,
        _timestamp(revision_hour),
    )

    with pytest.raises(ValueError, match=expected_error):
        SnapshotMember(
            ObservationLineageId("lineage-late"),
            NormalizedObservationId("observation-late"),
            VersionRef("late-v1"),
            ProvenanceId("provenance-late"),
            knowledge,
            EffectiveTimeRange(_timestamp(9), _timestamp(17)),
            revision,
        )
    with pytest.raises(ValueError, match=expected_error):
        ObservationConflictEvidence(
            NormalizedObservationId("observation-late"),
            ObservationLineageId("lineage-late"),
            VersionRef("late-v1"),
            knowledge,
            revision,
        )


def test_future_branch_and_revision_conflict_do_not_change_an_earlier_snapshot() -> None:
    original = _observation("original", lineage="lineage-1", version="v1")
    future_branch_a = _observation(
        "future-branch-a",
        lineage="lineage-1",
        version="v2",
        kind=RevisionKind.CORRECTION,
        predecessor="v1",
        available_hour=20,
    )
    future_branch_b = _observation(
        "future-branch-b",
        lineage="lineage-1",
        version="v3",
        kind=RevisionKind.RESTATEMENT,
        predecessor="v1",
        available_hour=20,
    )
    collection = RevisionCollection(
        original.lineage_id, (original, future_branch_a, future_branch_b)
    )

    historical = _snapshot("snapshot-before-branch", (collection,), cutoff_hour=13)
    later = _snapshot("snapshot-after-branch", (collection,), cutoff_hour=23)

    assert historical.members == (SnapshotMember.from_observation(original),)
    assert historical.revision_conflicts == ()
    assert later.members == ()
    assert len(later.revision_conflicts) == 1


def test_snapshot_selects_only_conflict_status_visible_at_its_cutoffs() -> None:
    observation = _observation("one")
    other = _observation("other")
    original_conflict = _conflict("conflict-1", (observation, other))
    resolved_later = _conflict(
        "conflict-1",
        (observation, other),
        status=ConflictStatus.RESOLVED,
        version="conflict-v2",
        kind=RevisionKind.CORRECTION,
        predecessor="conflict-v1",
        available_hour=20,
    )
    collections = (
        RevisionCollection(observation.lineage_id, (observation,)),
        RevisionCollection(other.lineage_id, (other,)),
    )

    before_resolution = _snapshot(
        "snapshot-conflict-before",
        collections,
        observation_conflicts=(original_conflict, resolved_later),
    )
    after_resolution = _snapshot(
        "snapshot-conflict-after",
        collections,
        cutoff_hour=23,
        observation_conflicts=(original_conflict, resolved_later),
    )

    assert before_resolution.members == ()
    assert before_resolution.observation_conflicts == (original_conflict,)
    assert after_resolution.members == tuple(
        sorted(
            (SnapshotMember.from_observation(observation), SnapshotMember.from_observation(other)),
            key=lambda member: member.lineage_id.value,
        )
    )
    assert after_resolution.observation_conflicts == ()


def test_unresolved_conflict_suppresses_only_its_exact_observation_version() -> None:
    original = _observation("reused", lineage="lineage-reused", version="v1")
    correction_template = _observation(
        "correction",
        lineage="lineage-reused",
        version="v2",
        kind=RevisionKind.CORRECTION,
        predecessor="v1",
        available_hour=14,
    )
    correction = replace(correction_template, observation_id=original.observation_id)
    other = _observation("other")
    conflict = _conflict("conflict-exact-version", (original, other), available_hour=14)

    snapshot = _snapshot(
        "snapshot-exact-version",
        (
            RevisionCollection(original.lineage_id, (original, correction)),
            RevisionCollection(other.lineage_id, (other,)),
        ),
        cutoff_hour=17,
        observation_conflicts=(conflict,),
    )

    assert snapshot.members == (SnapshotMember.from_observation(correction),)
    assert snapshot.observation_conflicts == (conflict,)


def test_conflict_suppression_requires_exact_lineage_observation_and_version_identity() -> None:
    targeted = _observation("targeted", lineage="lineage-a", version="v1")
    same_observation_and_version = replace(
        _observation("same-identity", lineage="lineage-b", version="v1"),
        observation_id=targeted.observation_id,
    )
    other = _observation("other-lineage", lineage="lineage-c", version="v1")
    conflict = _conflict("conflict-exact-triple", (targeted, other), available_hour=14)

    snapshot = _snapshot(
        "snapshot-exact-triple",
        tuple(
            RevisionCollection(observation.lineage_id, (observation,))
            for observation in (targeted, same_observation_and_version, other)
        ),
        cutoff_hour=17,
        observation_conflicts=(conflict,),
    )

    assert snapshot.members == (SnapshotMember.from_observation(same_observation_and_version),)
    assert snapshot.observation_conflicts == (conflict,)


def test_future_malformed_conflict_history_does_not_change_earlier_snapshot() -> None:
    observation = _observation("one")
    other = _observation("other")
    original_conflict = _conflict("conflict-1", (observation, other))
    future_branch_a = _conflict(
        "conflict-1",
        (observation, other),
        version="conflict-v2",
        kind=RevisionKind.CORRECTION,
        predecessor="conflict-v1",
        available_hour=20,
    )
    future_branch_b = _conflict(
        "conflict-1",
        (observation, other),
        version="conflict-v3",
        kind=RevisionKind.RESTATEMENT,
        predecessor="conflict-v1",
        available_hour=20,
    )
    conflicts = (original_conflict, future_branch_a, future_branch_b)
    collections = (
        RevisionCollection(observation.lineage_id, (observation,)),
        RevisionCollection(other.lineage_id, (other,)),
    )

    with pytest.raises(ValueError, match="branches"):
        audit_observation_conflict_history(ConflictId("conflict-1"), conflicts)
    historical = _snapshot(
        "snapshot-before-conflict-branch", collections, observation_conflicts=conflicts
    )

    assert historical.members == ()
    assert historical.observation_conflicts == (original_conflict,)


def test_snapshot_preserves_revision_and_observation_conflicts_without_selecting_winners() -> None:
    original = _observation("original", lineage="lineage-1", version="v1")
    branch_a = _observation(
        "branch-a",
        lineage="lineage-1",
        version="v2",
        kind=RevisionKind.CORRECTION,
        predecessor="v1",
    )
    branch_b = _observation(
        "branch-b",
        lineage="lineage-1",
        version="v3",
        kind=RevisionKind.RESTATEMENT,
        predecessor="v1",
    )
    conflicted = _observation("conflicted")
    other = _observation("other")
    conflict = _conflict("source-conflict-1", (conflicted, other))

    snapshot = _snapshot(
        "snapshot-conflicts",
        (
            RevisionCollection(original.lineage_id, (original, branch_a, branch_b)),
            RevisionCollection(conflicted.lineage_id, (conflicted,)),
            RevisionCollection(other.lineage_id, (other,)),
        ),
        observation_conflicts=(conflict,),
    )

    assert snapshot.members == ()
    assert len(snapshot.revision_conflicts) == 1
    assert snapshot.revision_conflicts[0].lineage_id == original.lineage_id
    assert snapshot.observation_conflicts == (conflict,)


def test_conflict_bearing_snapshot_manifest_and_equality_ignore_candidate_input_order() -> None:
    original = _observation("original", lineage="lineage-1", version="v1")
    branch_a = _observation(
        "branch-a",
        lineage="lineage-1",
        version="v2",
        kind=RevisionKind.CORRECTION,
        predecessor="v1",
    )
    branch_b = _observation(
        "branch-b",
        lineage="lineage-1",
        version="v3",
        kind=RevisionKind.RESTATEMENT,
        predecessor="v1",
    )
    conflicting = (branch_a, branch_b)
    forward_conflict = _conflict("source-conflict-1", conflicting)
    reverse_conflict = _conflict("source-conflict-1", tuple(reversed(conflicting)))

    forward = _snapshot(
        "snapshot-conflict-order",
        (RevisionCollection(original.lineage_id, (original, branch_a, branch_b)),),
        observation_conflicts=(forward_conflict,),
    )
    reverse = _snapshot(
        "snapshot-conflict-order",
        (RevisionCollection(original.lineage_id, (branch_b, original, branch_a)),),
        observation_conflicts=(reverse_conflict,),
    )

    assert forward == reverse
    assert forward.manifest_digest == reverse.manifest_digest
    assert forward.revision_conflicts[0].version_ids == (
        VersionRef("v1"),
        VersionRef("v2"),
        VersionRef("v3"),
    )


def test_duplicate_version_conflict_manifest_is_identical_for_every_input_permutation() -> None:
    original = _observation("original", lineage="lineage-1", version="v1")
    duplicate_a = _observation(
        "duplicate-a",
        lineage="lineage-1",
        version="v2",
        kind=RevisionKind.CORRECTION,
        predecessor="v1",
    )
    duplicate_b = _observation(
        "duplicate-b",
        lineage="lineage-1",
        version="v2",
        kind=RevisionKind.RESTATEMENT,
        predecessor="v1",
    )

    snapshots = tuple(
        _snapshot(
            "snapshot-duplicate-permutations",
            (RevisionCollection(original.lineage_id, candidate),),
        )
        for candidate in permutations((original, duplicate_a, duplicate_b))
    )

    assert all(snapshot == snapshots[0] for snapshot in snapshots)
    assert all(snapshot.manifest_digest == snapshots[0].manifest_digest for snapshot in snapshots)
    assert len(snapshots[0].revision_conflicts[0].visible_versions) == 3
    assert set(snapshots[0].revision_conflicts[0].visible_versions) == {
        original,
        duplicate_a,
        duplicate_b,
    }


def test_duplicate_version_tie_breaker_covers_every_serialized_evidence_family() -> None:
    original = _observation("original", lineage="lineage-1", version="v1")
    duplicate_template = _observation(
        "same-id",
        lineage="lineage-1",
        version="v2",
        kind=RevisionKind.CORRECTION,
        predecessor="v1",
    )
    duplicate = replace(
        duplicate_template,
        knowledge=replace(
            duplicate_template.knowledge,
            availability=Availability(_timestamp(10), TimestampQuality.KNOWN, _timestamp(10)),
        ),
        quality=QualityAssessment(
            QualityStatus.UNCERTAIN,
            (
                QualityFinding(
                    "base-warning",
                    QualitySeverity.WARNING,
                    "Base canonical quality evidence.",
                ),
            ),
        ),
    )
    provenance = duplicate.provenance
    raw_artifact = provenance.raw_artifacts[0]
    knowledge = duplicate.knowledge
    availability = knowledge.availability
    revision = duplicate.revision
    finding = duplicate.quality.findings[0]
    variants = (
        replace(
            duplicate,
            observation_id=NormalizedObservationId("observation-id-only-different"),
        ),
        replace(duplicate, observation_type="other-generic-record"),
        replace(
            duplicate,
            provenance=replace(provenance, provenance_id=ProvenanceId("provenance-other")),
        ),
        replace(
            duplicate,
            provenance=replace(
                provenance,
                raw_artifacts=(
                    RawArtifactReference(
                        RawArtifactId("raw-other"),
                        ContentIdentity.from_bytes(b"other"),
                        Availability(_timestamp(8), TimestampQuality.KNOWN, _timestamp(10)),
                        _timestamp(10),
                    ),
                ),
            ),
        ),
        replace(
            duplicate,
            provenance=replace(
                provenance,
                raw_artifacts=(
                    replace(raw_artifact, artifact_id=RawArtifactId("raw-artifact-id-only")),
                ),
            ),
        ),
        replace(
            duplicate,
            provenance=replace(
                provenance,
                raw_artifacts=(
                    replace(raw_artifact, content=ContentIdentity.from_bytes(b"changed")),
                ),
            ),
        ),
        replace(
            duplicate,
            provenance=replace(
                provenance,
                raw_artifacts=(
                    replace(
                        raw_artifact,
                        content=ContentIdentity(
                            raw_artifact.content.content_hash,
                            raw_artifact.content.byte_length + 1,
                        ),
                    ),
                ),
            ),
        ),
        replace(
            duplicate,
            provenance=replace(
                provenance,
                raw_artifacts=(
                    replace(
                        raw_artifact,
                        availability=replace(
                            raw_artifact.availability,
                            source_available_at=_timestamp(9),
                        ),
                    ),
                ),
            ),
        ),
        replace(
            duplicate,
            provenance=replace(
                provenance,
                raw_artifacts=(
                    replace(
                        raw_artifact,
                        availability=replace(
                            raw_artifact.availability,
                            ingested_at=_timestamp(9),
                        ),
                    ),
                ),
            ),
        ),
        replace(
            duplicate,
            provenance=replace(
                provenance,
                raw_artifacts=(
                    replace(
                        raw_artifact,
                        availability=Availability(
                            _timestamp(10),
                            TimestampQuality.INFERRED,
                            _timestamp(10),
                        ),
                    ),
                ),
            ),
        ),
        replace(
            duplicate,
            provenance=replace(
                provenance,
                raw_artifacts=(replace(raw_artifact, recorded_at=_timestamp(11)),),
            ),
        ),
        replace(
            duplicate,
            provenance=replace(provenance, schema_version=VersionRef("schema-v2")),
        ),
        replace(
            duplicate,
            provenance=replace(provenance, serialization_version=VersionRef("serialization-v2")),
        ),
        replace(
            duplicate,
            provenance=replace(provenance, normalizer_version=VersionRef("normalizer-v2")),
        ),
        replace(
            duplicate,
            knowledge=replace(
                knowledge,
                availability=replace(availability, source_available_at=_timestamp(9)),
            ),
        ),
        replace(
            duplicate,
            knowledge=replace(
                knowledge,
                availability=replace(availability, ingested_at=_timestamp(11)),
            ),
        ),
        replace(
            duplicate,
            knowledge=replace(
                knowledge,
                availability=replace(
                    availability,
                    source_availability_quality=TimestampQuality.INFERRED,
                ),
            ),
        ),
        replace(duplicate, knowledge=replace(knowledge, parsed_at=_timestamp(11))),
        replace(duplicate, knowledge=replace(knowledge, recorded_at=_timestamp(14))),
        replace(
            duplicate,
            effective_time=replace(duplicate.effective_time, effective_from=_timestamp(8)),
        ),
        replace(
            duplicate,
            effective_time=replace(duplicate.effective_time, effective_until=_timestamp(16)),
        ),
        replace(duplicate, revision=replace(revision, kind=RevisionKind.RESTATEMENT)),
        replace(
            duplicate,
            revision=replace(revision, predecessor_version_id=VersionRef("other-predecessor")),
        ),
        replace(
            duplicate,
            revision=replace(revision, revision_available_at=_timestamp(11)),
        ),
        replace(
            duplicate,
            quality=replace(duplicate.quality, status=QualityStatus.ACCEPTED),
        ),
        replace(
            duplicate,
            quality=replace(
                duplicate.quality,
                findings=(replace(finding, code="different-warning-code"),),
            ),
        ),
        replace(
            duplicate,
            quality=replace(
                duplicate.quality,
                findings=(replace(finding, severity=QualitySeverity.ERROR),),
            ),
        ),
        replace(
            duplicate,
            quality=replace(
                duplicate.quality,
                findings=(replace(finding, detail="Different canonical quality detail."),),
            ),
        ),
    )

    for index, variant in enumerate(variants):
        snapshots = tuple(
            _snapshot(
                f"snapshot-tie-breaker-{index}",
                (RevisionCollection(original.lineage_id, candidate),),
                cutoff_hour=20,
            )
            for candidate in permutations((original, duplicate, variant))
        )

        assert all(
            snapshot.revision_conflicts == snapshots[0].revision_conflicts for snapshot in snapshots
        )
        assert all(
            snapshot.manifest_digest == snapshots[0].manifest_digest for snapshot in snapshots
        )
        assert all(snapshot == snapshots[0] for snapshot in snapshots)


def test_snapshot_rejects_noncanonical_digest_and_derived_fields_cannot_be_injected() -> None:
    observation = _observation("one")
    member = SnapshotMember.from_observation(observation)
    query = _query()

    with pytest.raises(TypeError, match="members"):
        cast(Any, ImmutableDataSnapshot)(
            snapshot_id=DataSnapshotId("snapshot-invalid"),
            data_version=VersionRef("data-v1"),
            query=query,
            revision_collections=(),
            observation_conflict_versions=(),
            manifest_version=VersionRef("snapshot-manifest-v1"),
            created_at=_timestamp(14),
            members=(member,),
        )
    with pytest.raises(TypeError, match="revision_conflicts"):
        cast(Any, ImmutableDataSnapshot)(
            snapshot_id=DataSnapshotId("snapshot-fabricated-conflict"),
            data_version=VersionRef("data-v1"),
            query=query,
            revision_collections=(),
            observation_conflict_versions=(),
            manifest_version=VersionRef("snapshot-manifest-v1"),
            created_at=_timestamp(14),
            revision_conflicts=(),
        )
    valid = _snapshot(
        "snapshot-valid", (RevisionCollection(observation.lineage_id, (observation,)),)
    )
    assert valid.manifest_digest is not None
    with pytest.raises(ValueError, match="manifest_digest"):
        replace(valid, manifest_digest=ContentHash.from_bytes(b"wrong"))


def test_direct_snapshot_rederives_orphan_correction_and_matches_factory() -> None:
    correction = _observation(
        "orphan",
        version="v2",
        kind=RevisionKind.CORRECTION,
        predecessor="missing-v1",
    )
    collection = RevisionCollection(correction.lineage_id, (correction,))
    query = _query(13)
    direct = ImmutableDataSnapshot(
        DataSnapshotId("snapshot-orphan"),
        VersionRef("data-v1"),
        query,
        (collection,),
        (),
        VersionRef("snapshot-manifest-v1"),
        _timestamp(14),
    )
    factory = _snapshot("snapshot-orphan", (collection,))

    assert direct == factory
    assert direct.members == ()
    assert len(direct.revision_conflicts) == 1


def test_direct_snapshot_rejects_orphan_conflict_status_and_future_evidence() -> None:
    first = _observation("first")
    second = _observation("second")
    orphan_status = _conflict(
        "orphan-conflict",
        (first, second),
        version="conflict-v2",
        kind=RevisionKind.CORRECTION,
        predecessor="missing-v1",
    )

    with pytest.raises(ValueError, match="exactly one original"):
        ImmutableDataSnapshot(
            DataSnapshotId("snapshot-orphan-status"),
            VersionRef("data-v1"),
            _query(13),
            (
                RevisionCollection(first.lineage_id, (first,)),
                RevisionCollection(second.lineage_id, (second,)),
            ),
            (orphan_status,),
            VersionRef("snapshot-manifest-v1"),
            _timestamp(14),
        )

    future_first = _observation("future-first", available_hour=20)
    future_second = _observation("future-second", available_hour=20)
    status_with_future_evidence = _conflict(
        "future-evidence", (future_first, future_second), available_hour=10
    )
    with pytest.raises(ValueError, match="evidence"):
        ImmutableDataSnapshot(
            DataSnapshotId("snapshot-future-evidence"),
            VersionRef("data-v1"),
            _query(13),
            (
                RevisionCollection(future_first.lineage_id, (future_first,)),
                RevisionCollection(future_second.lineage_id, (future_second,)),
            ),
            (status_with_future_evidence,),
            VersionRef("snapshot-manifest-v1"),
            _timestamp(14),
        )


@pytest.mark.parametrize("axis", ["source", "ingestion", "revision", "parsing", "recording"])
def test_conflict_evidence_cannot_postdate_status_on_any_knowledge_axis(axis: str) -> None:
    first = _observation("first")
    second = _observation("second")
    knowledge = first.knowledge
    revision = first.revision
    if axis == "source":
        knowledge = KnowledgeTimeline(
            Availability(_timestamp(14), TimestampQuality.KNOWN, _timestamp(14)),
            _timestamp(14),
            _timestamp(14),
        )
        revision = replace(revision, revision_available_at=_timestamp(14))
    elif axis == "ingestion":
        knowledge = KnowledgeTimeline(
            Availability(_timestamp(10), TimestampQuality.KNOWN, _timestamp(14)),
            _timestamp(14),
            _timestamp(14),
        )
    elif axis == "revision":
        revision = replace(revision, revision_available_at=_timestamp(13))
    elif axis == "parsing":
        knowledge = replace(knowledge, parsed_at=_timestamp(14), recorded_at=_timestamp(14))
    else:
        knowledge = replace(knowledge, recorded_at=_timestamp(14))
    future_evidence = replace(first, knowledge=knowledge, revision=revision)
    conflict = _conflict("future-axis", (future_evidence, second), available_hour=10)

    with pytest.raises(ValueError, match="evidence"):
        _snapshot(
            f"snapshot-future-{axis}",
            (
                RevisionCollection(future_evidence.lineage_id, (future_evidence,)),
                RevisionCollection(second.lineage_id, (second,)),
            ),
            observation_conflicts=(conflict,),
        )


def test_conflict_evidence_is_immutable_and_resolved_status_cannot_be_snapshotted_as_current() -> (
    None
):
    first = _observation("first")
    second = _observation("second")
    replacement = _observation("replacement")
    original = _conflict("conflict-1", (first, second))
    rewritten_resolution = _conflict(
        "conflict-1",
        (first, replacement),
        status=ConflictStatus.RESOLVED,
        version="conflict-v2",
        kind=RevisionKind.CORRECTION,
        predecessor="conflict-v1",
        available_hour=14,
    )
    collections = tuple(
        RevisionCollection(value.lineage_id, (value,)) for value in (first, second, replacement)
    )
    with pytest.raises(ValueError, match="evidence must remain immutable"):
        _snapshot(
            "snapshot-rewritten-evidence",
            collections,
            cutoff_hour=17,
            observation_conflicts=(original, rewritten_resolution),
        )

    resolved = _conflict(
        "conflict-1",
        (first, second),
        status=ConflictStatus.RESOLVED,
        version="conflict-v2",
        kind=RevisionKind.CORRECTION,
        predecessor="conflict-v1",
        available_hour=14,
    )
    rewritten_detail = replace(resolved, detail="Rewritten conflict evidence.")
    with pytest.raises(ValueError, match="detail must remain immutable"):
        _snapshot(
            "snapshot-rewritten-detail",
            collections[:2],
            cutoff_hour=17,
            observation_conflicts=(original, rewritten_detail),
        )
    snapshot = _snapshot(
        "snapshot-resolved",
        collections[:2],
        cutoff_hour=17,
        observation_conflicts=(original, resolved),
    )

    assert snapshot.observation_conflicts == ()


def test_created_at_is_non_manifest_audit_metadata() -> None:
    observation = _observation("one")
    snapshot = _snapshot(
        "snapshot-audit-metadata", (RevisionCollection(observation.lineage_id, (observation,)),)
    )
    later_record = replace(snapshot, created_at=_timestamp(20))

    assert later_record == snapshot
    assert later_record.manifest_digest == snapshot.manifest_digest
    assert hash(later_record) == hash(snapshot)
