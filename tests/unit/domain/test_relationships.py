"""Tests for the bounded, directional, provenance-bearing relationship vocabulary."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime
from decimal import Decimal
from itertools import permutations
from typing import Any, cast

import pytest

from ai_trading_lab.domain.data import (
    Availability,
    ContentIdentity,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    NormalizedProvenance,
    PointInTimeQuery,
    RawArtifactReference,
    RevisionConflictKind,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.identifiers import (
    InstrumentId,
    IssuerId,
    ProvenanceId,
    RawArtifactId,
    RelationshipId,
    VersionRef,
)
from ai_trading_lab.domain.relationships import (
    IssuerEndpoint,
    Relationship,
    RelationshipCollection,
    RelationshipResolutionStatus,
    RelationshipRevisionSelection,
    RelationshipRevisionValidation,
    RelationshipType,
    SecurityEndpoint,
    audit_relationship_collection,
    resolve_security_issuer_relationship,
    select_relationship_at,
)
from ai_trading_lab.domain.temporal import EffectiveTimeRange, TimestampQuality, UtcTimestamp


def _timestamp(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 5, hour, tzinfo=UTC))


def _provenance() -> NormalizedProvenance:
    return NormalizedProvenance(
        ProvenanceId("provenance-1"),
        (
            RawArtifactReference(
                RawArtifactId("raw-1"),
                ContentIdentity.from_bytes(b"raw"),
                Availability(_timestamp(10), TimestampQuality.KNOWN, _timestamp(11)),
                _timestamp(11),
            ),
        ),
        VersionRef("schema-v1"),
        VersionRef("serialization-v1"),
        VersionRef("normalizer-v1"),
    )


def _knowledge(*, source_hour: int = 10) -> KnowledgeTimeline:
    return KnowledgeTimeline(
        Availability(_timestamp(source_hour), TimestampQuality.KNOWN, _timestamp(source_hour + 1)),
        _timestamp(source_hour + 2),
        _timestamp(source_hour + 3),
    )


def _query(*, cutoff_hour: int = 13, effective_hour: int = 10) -> PointInTimeQuery:
    return PointInTimeQuery(
        KnowledgeCutoffs(
            _timestamp(cutoff_hour),
            _timestamp(cutoff_hour),
            _timestamp(cutoff_hour),
            _timestamp(cutoff_hour),
            _timestamp(cutoff_hour),
        ),
        _timestamp(effective_hour),
    )


def _relationship(
    relationship_type: RelationshipType = RelationshipType.ISSUES,
    *,
    relationship_id: str = "relationship-1",
    version: str = "relationship-v1",
    kind: RevisionKind = RevisionKind.ORIGINAL,
    predecessor: str | None = None,
    source_hour: int = 10,
    effective_time: EffectiveTimeRange | None = None,
    confidence: Decimal = Decimal("0.9"),
    issuer_id: str = "issuer-1",
    instrument_id: str = "instrument-1",
) -> Relationship:
    issuer = IssuerEndpoint(IssuerId(issuer_id))
    security = SecurityEndpoint(InstrumentId(instrument_id))
    source, target = (
        (issuer, security) if relationship_type is RelationshipType.ISSUES else (security, issuer)
    )
    return Relationship(
        RelationshipId(relationship_id),
        relationship_type,
        source,
        target,
        effective_time or EffectiveTimeRange(_timestamp(9), _timestamp(16)),
        _knowledge(source_hour=source_hour),
        RevisionMetadata(
            kind,
            VersionRef(version),
            VersionRef(predecessor) if predecessor is not None else None,
            _timestamp(source_hour),
        ),
        _provenance(),
        confidence,
        VersionRef("confidence-method-v1"),
    )


def test_relationships_support_only_typed_endpoints_and_bounded_direction_matrix() -> None:
    issues = _relationship()
    issued_by = _relationship(RelationshipType.ISSUED_BY)

    assert issues.source == IssuerEndpoint(IssuerId("issuer-1"))
    assert issues.target == SecurityEndpoint(InstrumentId("instrument-1"))
    assert issued_by.source == SecurityEndpoint(InstrumentId("instrument-1"))
    assert issued_by.target == IssuerEndpoint(IssuerId("issuer-1"))
    assert not hasattr(issues, "traverse")
    assert not hasattr(issues, "neighbors")
    assert not hasattr(issues, "probability")


def test_relationships_reject_unapproved_direction_endpoint_and_type_combinations() -> None:
    issuer = IssuerEndpoint(IssuerId("issuer-1"))
    security = SecurityEndpoint(InstrumentId("instrument-1"))
    base = _relationship()

    with pytest.raises(ValueError, match="issues requires"):
        Relationship(
            base.relationship_id,
            RelationshipType.ISSUES,
            security,
            issuer,
            base.effective_time,
            base.knowledge,
            base.revision,
            base.provenance,
            base.confidence,
            base.confidence_methodology_version,
        )
    with pytest.raises(TypeError, match="IssuerEndpoint or SecurityEndpoint"):
        Relationship(
            base.relationship_id,
            RelationshipType.ISSUES,
            cast(Any, "unsupported"),
            security,
            base.effective_time,
            base.knowledge,
            base.revision,
            base.provenance,
            base.confidence,
            base.confidence_methodology_version,
        )
    with pytest.raises(TypeError):
        IssuerEndpoint(cast(Any, "issuer-1"))
    with pytest.raises(TypeError):
        SecurityEndpoint(cast(Any, "instrument-1"))


def test_relationship_eligibility_enforces_all_knowledge_cutoffs_and_effective_time() -> None:
    relationship = _relationship(source_hour=14)

    assert not relationship.is_eligible(_query(cutoff_hour=16))
    assert relationship.is_eligible(_query(cutoff_hour=17))
    assert not relationship.is_eligible(_query(cutoff_hour=17, effective_hour=16))


def test_relationship_rejects_revision_after_recording() -> None:
    relationship = _relationship()

    with pytest.raises(ValueError, match="revision_available_at must not be after recorded_at"):
        replace(
            relationship,
            revision=replace(
                relationship.revision,
                revision_available_at=_timestamp(20),
            ),
        )

    raw_reference = relationship.provenance.raw_artifacts[0]
    late_raw_reference = replace(
        raw_reference,
        availability=Availability(_timestamp(15), TimestampQuality.KNOWN, _timestamp(16)),
        recorded_at=_timestamp(16),
    )
    with pytest.raises(ValueError, match="contributing raw artifact"):
        replace(
            relationship,
            provenance=replace(
                relationship.provenance,
                raw_artifacts=(late_raw_reference,),
            ),
        )


def test_relationship_revisions_require_collection_selection_and_preserve_history() -> None:
    original = _relationship(version="v1")
    correction = _relationship(
        version="v2",
        kind=RevisionKind.CORRECTION,
        predecessor="v1",
        source_hour=14,
    )
    restatement = _relationship(
        version="v3",
        kind=RevisionKind.RESTATEMENT,
        predecessor="v2",
        source_hour=18,
    )
    collection = RelationshipCollection(
        original.relationship_id, (original, correction, restatement)
    )

    before = select_relationship_at(collection, _query(cutoff_hour=13))
    correction_visible = select_relationship_at(collection, _query(cutoff_hour=17))
    restatement_visible = select_relationship_at(collection, _query(cutoff_hour=21))

    assert before.relationship is original
    assert correction_visible.relationship is correction
    assert restatement_visible.relationship is restatement
    assert not correction.is_eligible(_query(cutoff_hour=17))


def test_relationship_retraction_and_future_branch_respect_visible_topology() -> None:
    original = _relationship(version="v1")
    future_a = _relationship(
        version="v2",
        kind=RevisionKind.CORRECTION,
        predecessor="v1",
        source_hour=20,
    )
    future_b = _relationship(
        version="v3",
        kind=RevisionKind.RETRACTION,
        predecessor="v1",
        source_hour=20,
    )
    collection = RelationshipCollection(original.relationship_id, (original, future_a, future_b))

    audit = audit_relationship_collection(collection)
    historical = select_relationship_at(collection, _query(cutoff_hour=13))
    later = select_relationship_at(collection, _query(cutoff_hour=23))

    assert audit.unresolved_conflict is not None
    assert audit.unresolved_conflict.kind is RevisionConflictKind.BRANCH
    assert historical.relationship is original
    assert historical.unresolved_conflict is None
    assert later.relationship is None
    assert later.unresolved_conflict is not None


def test_valid_relationship_retraction_removes_only_the_visible_relationship() -> None:
    original = _relationship(version="v1")
    retraction = _relationship(
        version="v2",
        kind=RevisionKind.RETRACTION,
        predecessor="v1",
        source_hour=14,
    )
    collection = RelationshipCollection(original.relationship_id, (original, retraction))

    before = select_relationship_at(collection, _query(cutoff_hour=13))
    after = select_relationship_at(collection, _query(cutoff_hour=17))

    assert before.relationship is original
    assert after.relationship is None
    assert after.retracted


def test_relationship_result_states_reject_mutable_ill_typed_and_contradictory_values() -> None:
    relationship = _relationship()

    with pytest.raises(TypeError, match="history must be a tuple"):
        RelationshipRevisionValidation(cast(Any, [relationship]), None)
    with pytest.raises(TypeError, match="RelationshipRevisionConflict"):
        RelationshipRevisionValidation(None, cast(Any, "not-a-conflict"))
    with pytest.raises(TypeError, match="relationship must be"):
        RelationshipRevisionSelection(cast(Any, "not-a-relationship"))
    with pytest.raises(TypeError, match="unresolved_conflict"):
        RelationshipRevisionSelection(None, cast(Any, "not-a-conflict"))
    with pytest.raises(TypeError, match="retracted must be a bool"):
        RelationshipRevisionSelection(None, retracted=cast(Any, "yes"))

    branch_a = _relationship(
        version="v2", kind=RevisionKind.CORRECTION, predecessor="v1", source_hour=11
    )
    branch_b = _relationship(
        version="v3", kind=RevisionKind.RESTATEMENT, predecessor="v1", source_hour=11
    )
    conflict = audit_relationship_collection(
        RelationshipCollection(relationship.relationship_id, (relationship, branch_a, branch_b))
    ).unresolved_conflict
    assert conflict is not None

    with pytest.raises(ValueError, match="at most one"):
        RelationshipRevisionSelection(None, conflict, retracted=True)


@pytest.mark.parametrize(
    ("versions", "expected_kind"),
    [
        (
            (
                _relationship(version="v1"),
                _relationship(
                    version="v2",
                    kind=RevisionKind.CORRECTION,
                    predecessor="missing",
                ),
            ),
            RevisionConflictKind.MISSING_PREDECESSOR,
        ),
        (
            (
                _relationship(version="v1"),
                _relationship(version="v2", kind=RevisionKind.CORRECTION, predecessor="v3"),
                _relationship(version="v3", kind=RevisionKind.RESTATEMENT, predecessor="v2"),
            ),
            RevisionConflictKind.CYCLE,
        ),
    ],
)
def test_relationship_history_failures_return_explicit_conflicts(
    versions: tuple[Relationship, ...], expected_kind: RevisionConflictKind
) -> None:
    collection = RelationshipCollection(RelationshipId("relationship-1"), versions)

    selection = select_relationship_at(collection, _query(cutoff_hour=20))

    assert selection.relationship is None
    assert selection.unresolved_conflict is not None
    assert selection.unresolved_conflict.kind is expected_kind


def test_cross_collection_issued_by_resolver_returns_one_canonical_conflict() -> None:
    first = _relationship(
        RelationshipType.ISSUED_BY,
        relationship_id="issued-by-a",
        issuer_id="issuer-a",
    )
    second = _relationship(
        RelationshipType.ISSUED_BY,
        relationship_id="issued-by-b",
        issuer_id="issuer-b",
    )
    collections = (
        RelationshipCollection(first.relationship_id, (first,)),
        RelationshipCollection(second.relationship_id, (second,)),
    )

    resolutions = tuple(
        resolve_security_issuer_relationship(candidate, InstrumentId("instrument-1"), _query())
        for candidate in permutations(collections)
    )

    assert all(resolution == resolutions[0] for resolution in resolutions)
    assert resolutions[0].status is RelationshipResolutionStatus.CONFLICT
    assert resolutions[0].relationship is None
    assert resolutions[0].unresolved_conflict is not None
    assert resolutions[0].unresolved_conflict.relationship_ids == (
        RelationshipId("issued-by-a"),
        RelationshipId("issued-by-b"),
    )
    assert "different issuers" in resolutions[0].unresolved_conflict.detail


def test_cross_collection_issues_resolver_has_canonical_zero_one_conflict_cardinality() -> None:
    first = _relationship(
        RelationshipType.ISSUES,
        relationship_id="issues-a",
        issuer_id="issuer-a",
    )
    second = _relationship(
        RelationshipType.ISSUES,
        relationship_id="issues-b",
        issuer_id="issuer-b",
    )
    first_collection = RelationshipCollection(first.relationship_id, (first,))
    second_collection = RelationshipCollection(second.relationship_id, (second,))

    no_match = resolve_security_issuer_relationship((), InstrumentId("instrument-1"), _query())
    exact = resolve_security_issuer_relationship(
        (first_collection,), InstrumentId("instrument-1"), _query()
    )
    conflicts = tuple(
        resolve_security_issuer_relationship(candidate, InstrumentId("instrument-1"), _query())
        for candidate in permutations((first_collection, second_collection))
    )

    assert no_match.status is RelationshipResolutionStatus.NO_MATCH
    assert exact.status is RelationshipResolutionStatus.EXACT_MATCH
    assert exact.relationship is first
    assert all(conflict == conflicts[0] for conflict in conflicts)
    assert conflicts[0].status is RelationshipResolutionStatus.CONFLICT
    assert conflicts[0].unresolved_conflict is not None
    assert conflicts[0].unresolved_conflict.relationship_ids == (
        RelationshipId("issues-a"),
        RelationshipId("issues-b"),
    )
    assert "different issuers" in conflicts[0].unresolved_conflict.detail


def test_expired_malformed_relationship_history_does_not_block_current_mapping() -> None:
    expired_original = _relationship(
        RelationshipType.ISSUED_BY,
        relationship_id="expired",
        version="v1",
        issuer_id="issuer-expired",
        effective_time=EffectiveTimeRange(_timestamp(1), _timestamp(2)),
    )
    expired_orphan = _relationship(
        RelationshipType.ISSUED_BY,
        relationship_id="expired",
        version="v2",
        kind=RevisionKind.CORRECTION,
        predecessor="missing",
        issuer_id="issuer-expired",
        effective_time=EffectiveTimeRange(_timestamp(1), _timestamp(2)),
    )
    current = _relationship(
        RelationshipType.ISSUED_BY,
        relationship_id="current",
        issuer_id="issuer-current",
    )
    expired_collection = RelationshipCollection(
        expired_original.relationship_id, (expired_orphan, expired_original)
    )
    current_collection = RelationshipCollection(current.relationship_id, (current,))

    current_resolution = resolve_security_issuer_relationship(
        (expired_collection, current_collection),
        InstrumentId("instrument-1"),
        _query(cutoff_hour=17, effective_hour=10),
    )
    expired_resolution = resolve_security_issuer_relationship(
        (current_collection, expired_collection),
        InstrumentId("instrument-1"),
        _query(cutoff_hour=17, effective_hour=1),
    )

    assert current_resolution.status is RelationshipResolutionStatus.EXACT_MATCH
    assert current_resolution.relationship is current
    assert expired_resolution.status is RelationshipResolutionStatus.CONFLICT
    assert expired_resolution.unresolved_conflict is not None
    assert expired_resolution.unresolved_conflict.relationship_ids == (RelationshipId("expired"),)


def test_cross_collection_relationship_resolver_ignores_unrelated_malformed_history() -> None:
    valid = _relationship(RelationshipType.ISSUED_BY, relationship_id="valid")
    unrelated_original = _relationship(
        RelationshipType.ISSUED_BY,
        relationship_id="unrelated",
        instrument_id="instrument-other",
        version="v1",
    )
    unrelated_orphan = _relationship(
        RelationshipType.ISSUED_BY,
        relationship_id="unrelated",
        instrument_id="instrument-other",
        version="v2",
        kind=RevisionKind.CORRECTION,
        predecessor="missing",
    )

    resolution = resolve_security_issuer_relationship(
        (
            RelationshipCollection(
                unrelated_original.relationship_id, (unrelated_orphan, unrelated_original)
            ),
            RelationshipCollection(valid.relationship_id, (valid,)),
        ),
        InstrumentId("instrument-1"),
        _query(cutoff_hour=17),
    )

    assert resolution.status is RelationshipResolutionStatus.EXACT_MATCH
    assert resolution.relationship is valid


@pytest.mark.parametrize("confidence", [Decimal("-0.01"), Decimal("1.01"), Decimal("NaN")])
def test_relationship_confidence_is_a_bounded_decimal_with_explicit_methodology(
    confidence: Decimal,
) -> None:
    with pytest.raises(ValueError):
        _relationship(confidence=confidence)
    with pytest.raises(TypeError):
        _relationship(confidence=cast(Any, 0.5))


def test_relationships_are_frozen_slotted_and_hashable() -> None:
    relationship = _relationship()

    assert hash(relationship) == hash(_relationship())
    assert not hasattr(relationship, "__dict__")
    with pytest.raises(FrozenInstanceError):
        relationship.relationship_type = RelationshipType.ISSUED_BY  # type: ignore[misc]
