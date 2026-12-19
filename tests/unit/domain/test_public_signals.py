"""Unit tests for immutable M4 public-signal evidence contracts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from ai_trading_lab.domain.data import (
    Availability,
    ContentIdentity,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    NormalizedProvenance,
    QualityAssessment,
    QualityStatus,
    RawArtifact,
    RawArtifactReference,
    RevisionConflictKind,
    RevisionKind,
    RevisionMetadata,
    SourceReference,
    TimestampFact,
)
from ai_trading_lab.domain.identifiers import (
    DisclosureDocumentId,
    DisclosureLineageId,
    EarningsCalendarEntryId,
    EarningsCalendarLineageId,
    EstimateLineageId,
    IssuerId,
    ProvenanceId,
    PublicDocumentId,
    RawArtifactId,
    ReleaseFamilyId,
    VersionRef,
)
from ai_trading_lab.domain.public_signals import (
    AcquisitionMetadata,
    DisclosureDocument,
    DisclosureKind,
    DocumentTimeline,
    EarningsCalendarEntry,
    EarningsReleaseTiming,
    EstimateSelection,
    EstimateVersion,
    PublicDocumentEnvelope,
    PublicSignalBatch,
    PublicSourcePolicy,
    RawRetentionMode,
    ReleaseFamily,
    audit_calendar_history,
    audit_disclosure_history,
    audit_estimate_history,
    build_exact_content_release_family,
    public_source_policy_definition,
    select_calendar_entry_at,
    select_disclosure_at,
    select_estimate_version_at,
    visible_estimate_versions,
)
from ai_trading_lab.domain.temporal import TimestampQuality, TimestampRole, UtcTimestamp


def _time(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 7, hour, tzinfo=UTC))


def _quality() -> QualityAssessment:
    return QualityAssessment(QualityStatus.ACCEPTED)


def _without_source_evidence(fact: TimestampFact, missing_evidence: str) -> TimestampFact:
    if missing_evidence == "original_text":
        return replace(fact, original_text=None)
    assert missing_evidence == "original_timezone"
    return replace(fact, original_timezone=None)


def _document(
    policy: PublicSourcePolicy = PublicSourcePolicy.SYNTHETIC_RETAIN_EXACT_BYTES,
) -> PublicDocumentEnvelope:
    content = b"synthetic public document"
    policy_definition = public_source_policy_definition(policy)
    source = SourceReference(
        policy_definition.source_id,
        f"https://{policy_definition.allowed_hosts[0]}/fixture",
    )
    artifact = RawArtifact(
        RawArtifactId("raw-public-1"),
        ProvenanceId("raw-provenance-1"),
        source,
        ContentIdentity.from_bytes(content),
        Availability(_time(1), TimestampQuality.KNOWN, _time(2)),
        _time(4),
        _quality(),
        (TimestampFact(TimestampRole.SOURCE_PUBLISHED_AT, _time(1), TimestampQuality.KNOWN),),
        "application/xml",
    )
    return PublicDocumentEnvelope(
        PublicDocumentId("public-document-1"),
        policy_definition.source_kind,
        artifact,
        policy_definition.retention,
        policy_definition.retention_terms_version,
        AcquisitionMetadata(
            _time(0),
            source,
            source,
            200,
            "application/xml",
            ContentIdentity.from_bytes(content),
            len(content),
        ),
        policy,
        content if policy_definition.retention is RawRetentionMode.RETAIN_EXACT_BYTES else None,
    )


def _knowledge() -> KnowledgeTimeline:
    return KnowledgeTimeline(
        Availability(_time(1), TimestampQuality.KNOWN, _time(2)), _time(3), _time(4)
    )


def _revision(version: str = "estimate-v1", predecessor: str | None = None) -> RevisionMetadata:
    return RevisionMetadata(
        RevisionKind.ORIGINAL if predecessor is None else RevisionKind.CORRECTION,
        VersionRef(version),
        None if predecessor is None else VersionRef(predecessor),
        _time(1 if predecessor is None else 5),
    )


def _estimate(version: str = "estimate-v1", predecessor: str | None = None) -> EstimateVersion:
    document = _document()
    revision = _revision(version, predecessor)
    knowledge = _knowledge()
    if predecessor is not None:
        knowledge = KnowledgeTimeline(
            Availability(_time(5), TimestampQuality.KNOWN, _time(6)), _time(7), _time(8)
        )
    return EstimateVersion(
        EstimateLineageId("estimate-lineage-1"),
        "eps-consensus-q3",
        "eps",
        "FY2026Q3",
        Decimal("1.25") if predecessor is None else Decimal("1.35"),
        document,
        NormalizedProvenance(
            ProvenanceId(f"estimate-provenance-{version}"),
            (
                RawArtifactReference(
                    document.artifact.artifact_id,
                    document.artifact.content,
                    document.artifact.availability,
                    document.artifact.recorded_at,
                ),
            ),
            VersionRef("schema-v1"),
            VersionRef("serialization-v1"),
            VersionRef("normalizer-v1"),
        ),
        knowledge,
        revision,
        _quality(),
    )


def _cutoffs(hour: int) -> KnowledgeCutoffs:
    return KnowledgeCutoffs(_time(hour), _time(hour), _time(hour), _time(hour), _time(hour))


def _calendar(
    version: str = "calendar-v1", predecessor: str | None = None
) -> EarningsCalendarEntry:
    knowledge = _knowledge()
    if predecessor is not None:
        knowledge = KnowledgeTimeline(
            Availability(_time(5), TimestampQuality.KNOWN, _time(6)), _time(7), _time(8)
        )
    return EarningsCalendarEntry(
        EarningsCalendarEntryId(f"calendar-entry-{version}"),
        EarningsCalendarLineageId("calendar-lineage-1"),
        IssuerId("issuer-1"),
        TimestampFact(
            TimestampRole.CALENDAR_EVENT_AT,
            _time(23),
            TimestampQuality.KNOWN,
            "2026-08-07 after market close",
            "America/New_York",
        ),
        EarningsReleaseTiming.AMC,
        _document(),
        knowledge,
        _revision(version, predecessor),
        _quality(),
    )


def _disclosure(
    version: str = "disclosure-v1", predecessor: str | None = None
) -> DisclosureDocument:
    knowledge = _knowledge()
    if predecessor is not None:
        knowledge = KnowledgeTimeline(
            Availability(_time(5), TimestampQuality.KNOWN, _time(6)), _time(7), _time(8)
        )
    return DisclosureDocument(
        DisclosureDocumentId(f"disclosure-document-{version}"),
        DisclosureLineageId("disclosure-lineage-1"),
        DisclosureKind.SEC_FORM_4,
        _document(),
        TimestampFact(TimestampRole.FIRST_SEEN_AT, _time(2), TimestampQuality.KNOWN),
        TimestampFact(
            TimestampRole.TRANSACTION_AT,
            _time(0),
            TimestampQuality.KNOWN,
            "2026-08-07 00:00 UTC",
            "UTC",
        ),
        TimestampFact(
            TimestampRole.DISCLOSED_AT,
            _time(1),
            TimestampQuality.KNOWN,
            "2026-08-07 01:00 UTC",
            "UTC",
        ),
        TimestampFact(
            TimestampRole.FILING_ACCEPTED_AT,
            _time(1),
            TimestampQuality.KNOWN,
            "2026-08-07 01:00:00Z",
            "UTC",
        ),
        knowledge,
        _revision(version, predecessor),
        _quality(),
    )


def test_retention_mode_binds_exact_bytes_or_prohibits_them() -> None:
    document = _document()
    assert document.raw_bytes == b"synthetic public document"
    metadata_only = _document(PublicSourcePolicy.SYNTHETIC_METADATA_ONLY)
    assert metadata_only.raw_bytes is None

    with pytest.raises(ValueError, match="metadata-only"):
        PublicDocumentEnvelope(
            metadata_only.document_id,
            metadata_only.source_kind,
            metadata_only.artifact,
            metadata_only.retention,
            metadata_only.retention_terms_version,
            metadata_only.acquisition,
            metadata_only.source_policy,
            b"must not be retained",
        )

    with pytest.raises(ValueError, match="predeclared source policy"):
        replace(document, retention=RawRetentionMode.METADATA_ONLY)

    unapproved_source = SourceReference(
        document.artifact.source.source_id, "https://unapproved.synthetic.test/fixture"
    )
    with pytest.raises(
        ValueError, match="artifact source must match the predeclared source policy"
    ):
        replace(
            document,
            artifact=replace(document.artifact, source=unapproved_source),
            acquisition=replace(document.acquisition, final_source=unapproved_source),
        )


@pytest.mark.parametrize(
    ("acquisition", "message"),
    (
        (
            lambda document: replace(document.acquisition, content_type="text/html"),
            "content type",
        ),
        (
            lambda document: replace(document.acquisition, byte_length=257),
            "byte length",
        ),
        (
            lambda document: replace(
                document.acquisition, content=ContentIdentity.from_bytes(b"different evidence")
            ),
            "content identity",
        ),
        (
            lambda document: replace(
                document.acquisition,
                requested_source=SourceReference(
                    document.artifact.source.source_id,
                    "https://exact-bytes.synthetic.test/request",
                ),
                redirects=(
                    SourceReference(
                        document.artifact.source.source_id,
                        "https://exact-bytes.synthetic.test/redirect",
                    ),
                ),
            ),
            "redirect count",
        ),
    ),
)
def test_direct_envelope_construction_enforces_closed_policy_transport_evidence(
    acquisition: Callable[[PublicDocumentEnvelope], AcquisitionMetadata], message: str
) -> None:
    document = _document()
    with pytest.raises(ValueError, match=message):
        replace(document, acquisition=acquisition(document))


def test_envelope_is_frozen_and_slotted() -> None:
    document = _document()
    assert not hasattr(document, "__dict__")
    with pytest.raises(FrozenInstanceError):
        document.raw_bytes = b"changed"  # type: ignore[misc]


def test_estimate_history_preserves_visible_revisions_without_latest_requery() -> None:
    original = _estimate()
    correction = _estimate("estimate-v2", "estimate-v1")

    assert visible_estimate_versions((original, correction), _cutoffs(4)) == (original,)
    assert visible_estimate_versions((original, correction), _cutoffs(8)) == (original, correction)


@pytest.mark.parametrize("value", (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")))
def test_estimate_value_must_be_finite_when_present(value: Decimal) -> None:
    with pytest.raises(ValueError, match="finite Decimal"):
        replace(_estimate(), value=value)


def test_estimate_selection_retains_a_cutoff_hidden_predecessor_as_an_explicit_conflict() -> None:
    original = replace(
        _estimate(),
        knowledge=KnowledgeTimeline(
            Availability(_time(1), TimestampQuality.KNOWN, _time(2)), _time(3), _time(9)
        ),
    )
    correction = _estimate("estimate-v2", "estimate-v1")

    assert visible_estimate_versions((original, correction), _cutoffs(8)) == (correction,)
    selection = select_estimate_version_at((original, correction), _cutoffs(8))
    assert selection == EstimateSelection(None, selection.unresolved_conflict)
    assert selection.unresolved_conflict is not None
    assert selection.unresolved_conflict.kind is RevisionConflictKind.MISSING_PREDECESSOR


def test_estimate_selection_uses_only_the_visible_revision_subgraph() -> None:
    original = _estimate()
    correction = _estimate("estimate-v2", "estimate-v1")
    future_branch = _estimate("estimate-v3", "estimate-v1")

    assert select_estimate_version_at((original, correction, future_branch), _cutoffs(4)) == (
        EstimateSelection(original)
    )
    selection = select_estimate_version_at((original, correction, future_branch), _cutoffs(8))
    assert selection.estimate is None
    assert selection.unresolved_conflict is not None
    assert selection.unresolved_conflict.kind is RevisionConflictKind.BRANCH


@pytest.mark.parametrize(
    ("versions", "kind"),
    (
        ((_estimate("estimate-v2", "missing-v1"),), RevisionConflictKind.MISSING_PREDECESSOR),
        (
            (
                _estimate(),
                _estimate("estimate-v2", "estimate-v1"),
                _estimate("estimate-v3", "estimate-v1"),
            ),
            RevisionConflictKind.BRANCH,
        ),
        (
            (
                _estimate("estimate-v2", "estimate-v3"),
                _estimate("estimate-v3", "estimate-v2"),
            ),
            RevisionConflictKind.CYCLE,
        ),
        (
            (_estimate(), replace(_estimate(), value=Decimal("1.30"))),
            RevisionConflictKind.MALFORMED,
        ),
        ((_estimate(), _estimate()), RevisionConflictKind.MALFORMED),
    ),
)
def test_estimate_malformed_topologies_are_preserved_for_explicit_selection_conflicts(
    versions: tuple[EstimateVersion, ...], kind: RevisionConflictKind
) -> None:
    assert PublicSignalBatch(documents=(_document(),), estimate_versions=versions)
    visible = visible_estimate_versions(versions, _cutoffs(8))
    assert visible == versions
    audit = audit_estimate_history(visible)
    assert audit.unresolved_conflict is not None
    assert audit.unresolved_conflict.kind is kind
    selection = select_estimate_version_at(versions, _cutoffs(8))
    assert selection.estimate is None
    assert selection.unresolved_conflict == audit.unresolved_conflict


def test_exact_content_release_family_deduplicates_without_claiming_corroboration() -> None:
    document = _document()
    duplicate = PublicDocumentEnvelope(
        PublicDocumentId("public-document-2"),
        document.source_kind,
        document.artifact,
        document.retention,
        document.retention_terms_version,
        document.acquisition,
        document.source_policy,
        document.raw_bytes,
    )

    family = build_exact_content_release_family(
        ReleaseFamilyId("release-family-1"), (document, duplicate), _time(4)
    )

    assert family.member_document_ids == (document.document_id, duplicate.document_id)
    second_family = build_exact_content_release_family(
        ReleaseFamilyId("release-family-2"), (document, duplicate), _time(4)
    )
    with pytest.raises(ValueError, match="exact content identity"):
        PublicSignalBatch(documents=(document, duplicate), release_families=(family, second_family))


def test_calendar_and_disclosure_availability_use_acquisition_evidence_not_event_dates() -> None:
    document = _document()
    calendar = EarningsCalendarEntry(
        EarningsCalendarEntryId("calendar-1"),
        EarningsCalendarLineageId("calendar-lineage-1"),
        IssuerId("issuer-1"),
        TimestampFact(
            TimestampRole.CALENDAR_EVENT_AT,
            _time(23),
            TimestampQuality.KNOWN,
            "2026-08-07 after market close",
            "America/New_York",
        ),
        EarningsReleaseTiming.AMC,
        document,
        _knowledge(),
        _revision("calendar-v1"),
        _quality(),
    )
    disclosure = DisclosureDocument(
        DisclosureDocumentId("disclosure-1"),
        DisclosureLineageId("disclosure-lineage-1"),
        DisclosureKind.SEC_FORM_4,
        document,
        TimestampFact(TimestampRole.FIRST_SEEN_AT, _time(2), TimestampQuality.KNOWN),
        TimestampFact(
            TimestampRole.TRANSACTION_AT,
            _time(0),
            TimestampQuality.KNOWN,
            "2026-08-07 00:00 UTC",
            "UTC",
        ),
        TimestampFact(
            TimestampRole.DISCLOSED_AT,
            _time(1),
            TimestampQuality.KNOWN,
            "2026-08-07 01:00 UTC",
            "UTC",
        ),
        TimestampFact(
            TimestampRole.FILING_ACCEPTED_AT,
            _time(1),
            TimestampQuality.KNOWN,
            "2026-08-07 01:00:00Z",
            "UTC",
        ),
        _knowledge(),
        _revision("disclosure-v1"),
        _quality(),
    )

    assert calendar.is_knowledge_eligible(_cutoffs(4))
    assert disclosure.is_knowledge_eligible(_cutoffs(4))
    assert not disclosure.is_knowledge_eligible(_cutoffs(0))
    assert PublicSignalBatch(
        documents=(document,), calendar_entries=(calendar,), disclosures=(disclosure,)
    )


def test_batch_requires_exact_top_level_document_closure_for_every_nested_envelope() -> None:
    document = _document()
    assert document.timeline is not None
    conflicting_document = replace(
        document,
        timeline=DocumentTimeline(
            (
                *document.timeline.facts,
                TimestampFact(TimestampRole.FIRST_SEEN_AT, _time(2), TimestampQuality.KNOWN),
            )
        ),
    )
    calendar = EarningsCalendarEntry(
        EarningsCalendarEntryId("calendar-1"),
        EarningsCalendarLineageId("calendar-lineage-1"),
        IssuerId("issuer-1"),
        TimestampFact(
            TimestampRole.CALENDAR_EVENT_AT,
            _time(23),
            TimestampQuality.KNOWN,
            "2026-08-07 after market close",
            "America/New_York",
        ),
        EarningsReleaseTiming.AMC,
        conflicting_document,
        _knowledge(),
        _revision("calendar-v1"),
        _quality(),
    )

    with pytest.raises(ValueError, match="different immutable payloads"):
        PublicSignalBatch(documents=(document,), calendar_entries=(calendar,))
    with pytest.raises(ValueError, match="present in batch documents"):
        PublicSignalBatch(calendar_entries=(calendar,))


def test_document_timeline_retains_first_seen_and_alerted_facts_with_quality() -> None:
    document = _document()
    timeline = DocumentTimeline(
        (
            *DocumentTimeline.from_artifact(document.artifact).facts,
            TimestampFact(TimestampRole.FIRST_SEEN_AT, _time(2), TimestampQuality.INFERRED),
            TimestampFact(TimestampRole.ALERTED_AT, _time(5), TimestampQuality.KNOWN),
        )
    )
    retained = replace(document, timeline=timeline)

    assert retained.timeline is not None
    assert retained.timeline.fact(TimestampRole.FIRST_SEEN_AT) == TimestampFact(
        TimestampRole.FIRST_SEEN_AT, _time(2), TimestampQuality.INFERRED
    )
    assert retained.timeline.fact(TimestampRole.ALERTED_AT) == TimestampFact(
        TimestampRole.ALERTED_AT, _time(5), TimestampQuality.KNOWN
    )


@pytest.mark.parametrize(
    "role",
    (
        TimestampRole.CALENDAR_EVENT_AT,
        TimestampRole.TRANSACTION_AT,
        TimestampRole.DISCLOSED_AT,
        TimestampRole.FILING_ACCEPTED_AT,
    ),
)
@pytest.mark.parametrize("missing_evidence", ("original_text", "original_timezone"))
def test_document_timeline_requires_original_evidence_for_m4_source_roles(
    role: TimestampRole, missing_evidence: str
) -> None:
    document = _document()
    fact = _without_source_evidence(
        TimestampFact(role, _time(2), TimestampQuality.KNOWN, "source timestamp", "UTC"),
        missing_evidence,
    )

    with pytest.raises(ValueError, match="original source text and timezone evidence"):
        DocumentTimeline((*DocumentTimeline.from_artifact(document.artifact).facts, fact))


def test_document_timeline_keeps_generic_timestamp_facts_permissive() -> None:
    document = _document()
    generic = TimestampFact(TimestampRole.SOURCE_EVENT_AT, _time(2), TimestampQuality.KNOWN)

    timeline = DocumentTimeline((*DocumentTimeline.from_artifact(document.artifact).facts, generic))

    assert timeline.fact(TimestampRole.SOURCE_EVENT_AT) == generic


def test_release_family_direct_construction_and_batch_membership_require_exact_documents() -> None:
    document = _document()
    duplicate = replace(document, document_id=PublicDocumentId("public-document-2"))
    family = ReleaseFamily(ReleaseFamilyId("release-family-1"), (document, duplicate), _time(4))

    assert family.member_document_ids == (document.document_id, duplicate.document_id)
    with pytest.raises(ValueError, match="must not predate"):
        ReleaseFamily(ReleaseFamilyId("release-family-2"), (document,), _time(3))
    with pytest.raises(ValueError, match="present in batch documents"):
        PublicSignalBatch(documents=(document,), release_families=(family,))


def test_estimate_history_reports_duplicate_and_malformed_lineage_topology() -> None:
    original = _estimate()
    mixed_metric = replace(_estimate("estimate-v2", "estimate-v1"), metric="revenue")
    disconnected = _estimate("estimate-v3", "missing-version")

    mixed = audit_estimate_history((original, mixed_metric))
    assert mixed.unresolved_conflict is not None
    assert mixed.unresolved_conflict.kind is RevisionConflictKind.MALFORMED
    missing = audit_estimate_history((disconnected,))
    assert missing.unresolved_conflict is not None
    assert missing.unresolved_conflict.kind is RevisionConflictKind.MISSING_PREDECESSOR
    assert PublicSignalBatch(documents=(original.document,), estimate_versions=(original, original))


@pytest.mark.parametrize(
    ("field", "wrong_role"),
    (
        ("scheduled_for", TimestampRole.ALERTED_AT),
        ("transaction_at", TimestampRole.FIRST_SEEN_AT),
        ("disclosed_at", TimestampRole.PARSED_AT),
        ("filing_accepted_at", TimestampRole.INGESTED_AT),
    ),
)
def test_calendar_and_disclosure_facts_reject_local_timestamp_roles(
    field: str, wrong_role: TimestampRole
) -> None:
    fact = TimestampFact(wrong_role, _time(2), TimestampQuality.KNOWN)
    with pytest.raises(ValueError, match="timestamp role"):
        if field == "scheduled_for":
            replace(_calendar(), scheduled_for=fact)
        elif field == "transaction_at":
            replace(_disclosure(), transaction_at=fact)
        elif field == "disclosed_at":
            replace(_disclosure(), disclosed_at=fact)
        else:
            replace(_disclosure(), filing_accepted_at=fact)


def test_calendar_and_disclosure_facts_retain_semantic_quality_and_original_evidence() -> None:
    calendar = _calendar()
    disclosure = _disclosure()

    assert calendar.scheduled_for.role is TimestampRole.CALENDAR_EVENT_AT
    assert calendar.scheduled_for.quality is TimestampQuality.KNOWN
    assert calendar.scheduled_for.original_text == "2026-08-07 after market close"
    assert calendar.scheduled_for.original_timezone == "America/New_York"
    assert disclosure.transaction_at is not None
    assert disclosure.transaction_at.role is TimestampRole.TRANSACTION_AT
    assert disclosure.transaction_at.original_text == "2026-08-07 00:00 UTC"
    assert disclosure.transaction_at.original_timezone == "UTC"
    assert disclosure.disclosed_at is not None
    assert disclosure.disclosed_at.role is TimestampRole.DISCLOSED_AT
    assert disclosure.disclosed_at.original_text == "2026-08-07 01:00 UTC"
    assert disclosure.disclosed_at.original_timezone == "UTC"
    assert disclosure.filing_accepted_at is not None
    assert disclosure.filing_accepted_at.role is TimestampRole.FILING_ACCEPTED_AT
    assert disclosure.filing_accepted_at.original_text == "2026-08-07 01:00:00Z"
    assert disclosure.filing_accepted_at.original_timezone == "UTC"


@pytest.mark.parametrize(
    ("field", "missing_evidence"),
    (
        ("scheduled_for", "original_text"),
        ("scheduled_for", "original_timezone"),
        ("transaction_at", "original_text"),
        ("transaction_at", "original_timezone"),
        ("disclosed_at", "original_text"),
        ("disclosed_at", "original_timezone"),
        ("filing_accepted_at", "original_text"),
        ("filing_accepted_at", "original_timezone"),
    ),
)
def test_calendar_and_disclosure_facts_require_original_source_evidence(
    field: str, missing_evidence: str
) -> None:
    with pytest.raises(ValueError, match="original source text and timezone evidence"):
        if field == "scheduled_for":
            calendar = _calendar()
            replace(
                calendar,
                scheduled_for=_without_source_evidence(calendar.scheduled_for, missing_evidence),
            )
        elif field == "transaction_at":
            disclosure = _disclosure()
            assert disclosure.transaction_at is not None
            replace(
                disclosure,
                transaction_at=_without_source_evidence(
                    disclosure.transaction_at, missing_evidence
                ),
            )
        elif field == "disclosed_at":
            disclosure = _disclosure()
            assert disclosure.disclosed_at is not None
            replace(
                disclosure,
                disclosed_at=_without_source_evidence(disclosure.disclosed_at, missing_evidence),
            )
        else:
            assert field == "filing_accepted_at"
            disclosure = _disclosure()
            assert disclosure.filing_accepted_at is not None
            replace(
                disclosure,
                filing_accepted_at=_without_source_evidence(
                    disclosure.filing_accepted_at, missing_evidence
                ),
            )


def test_calendar_and_disclosure_select_only_the_terminal_cutoff_visible_revision() -> None:
    calendar_original = _calendar()
    calendar_correction = _calendar("calendar-v2", "calendar-v1")
    disclosure_original = _disclosure()
    disclosure_correction = _disclosure("disclosure-v2", "disclosure-v1")

    assert select_calendar_entry_at(
        (calendar_original, calendar_correction), _cutoffs(4)
    ).entry == (calendar_original)
    assert select_calendar_entry_at(
        (calendar_original, calendar_correction), _cutoffs(8)
    ).entry == (calendar_correction)
    assert select_disclosure_at(
        (disclosure_original, disclosure_correction), _cutoffs(4)
    ).disclosure == (disclosure_original)
    assert select_disclosure_at(
        (disclosure_original, disclosure_correction), _cutoffs(8)
    ).disclosure == (disclosure_correction)


def test_calendar_and_disclosure_revision_topology_remains_an_explicit_conflict() -> None:
    calendar_original = _calendar()
    calendar_branch = _calendar("calendar-v2", "calendar-v1")
    calendar_second_branch = _calendar("calendar-v3", "calendar-v1")
    disclosure_missing_predecessor = _disclosure("disclosure-v2", "missing-v1")
    disclosure_cycle_left = _disclosure("disclosure-v2", "disclosure-v3")
    disclosure_cycle_right = _disclosure("disclosure-v3", "disclosure-v2")
    duplicate_calendar_version = replace(
        calendar_original,
        entry_id=EarningsCalendarEntryId("calendar-entry-duplicate-v1"),
    )

    assert (
        audit_calendar_history(
            (calendar_original, calendar_branch, calendar_second_branch)
        ).unresolved_conflict
        is not None
    )
    branch = select_calendar_entry_at(
        (calendar_original, calendar_branch, calendar_second_branch), _cutoffs(8)
    )
    assert branch.entry is None
    assert branch.unresolved_conflict is not None
    assert branch.unresolved_conflict.kind is RevisionConflictKind.BRANCH
    missing = select_disclosure_at((disclosure_missing_predecessor,), _cutoffs(8))
    assert missing.disclosure is None
    assert missing.unresolved_conflict is not None
    assert missing.unresolved_conflict.kind is RevisionConflictKind.MISSING_PREDECESSOR
    cycle = audit_disclosure_history((disclosure_cycle_left, disclosure_cycle_right))
    assert cycle.unresolved_conflict is not None
    assert cycle.unresolved_conflict.kind is RevisionConflictKind.CYCLE
    duplicate = select_calendar_entry_at(
        (calendar_original, duplicate_calendar_version), _cutoffs(4)
    )
    assert duplicate.entry is None
    assert duplicate.unresolved_conflict is not None
    assert duplicate.unresolved_conflict.kind is RevisionConflictKind.MALFORMED


def test_estimate_provenance_must_exactly_match_its_document_raw_reference() -> None:
    estimate = _estimate()
    document = estimate.document
    mismatched = RawArtifactReference(
        document.artifact.artifact_id,
        document.artifact.content,
        Availability(_time(0), TimestampQuality.KNOWN, _time(2)),
        document.artifact.recorded_at,
    )
    provenance = replace(estimate.provenance, raw_artifacts=(mismatched,))

    with pytest.raises(ValueError, match="exactly retain"):
        replace(estimate, provenance=provenance)


def test_batch_rejects_conflicting_raw_artifact_references_across_document_closure() -> None:
    document = _document()
    conflicting_artifact = replace(
        document.artifact,
        recorded_at=_time(5),
    )
    conflicting_document = replace(
        document,
        document_id=PublicDocumentId("public-document-2"),
        artifact=conflicting_artifact,
        timeline=None,
    )

    with pytest.raises(ValueError, match="exactly one complete immutable payload"):
        PublicSignalBatch(documents=(document, conflicting_document))

    different_source = SourceReference(
        document.artifact.source.source_id,
        "https://exact-bytes.synthetic.test/another-fixture",
    )
    source_conflicting_document = replace(
        document,
        document_id=PublicDocumentId("public-document-3"),
        artifact=replace(document.artifact, source=different_source),
        acquisition=replace(document.acquisition, final_source=different_source),
        timeline=None,
    )

    with pytest.raises(ValueError, match="exactly one complete immutable payload"):
        PublicSignalBatch(documents=(document, source_conflicting_document))
