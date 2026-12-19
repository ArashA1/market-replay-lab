"""Tests for one-shot public-signal recording without any order surface."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from ai_trading_lab.adapters.storage.filesystem import FilesystemContentAddressedByteStore
from ai_trading_lab.adapters.storage.public_signal_metadata import (
    LocalAppendOnlyPublicSignalMetadataStore,
)
from ai_trading_lab.application.ports.public_signals import (
    AcquisitionState,
    PublicSignalAcquisitionRequest,
    PublicSignalAcquisitionResult,
)
from ai_trading_lab.application.public_signal_acquisition import AcquireAndRecordPublicSignals
from ai_trading_lab.domain.data import (
    Availability,
    ContentIdentity,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    NormalizedProvenance,
    QualityAssessment,
    QualityFinding,
    QualitySeverity,
    QualityStatus,
    RawArtifact,
    RawArtifactReference,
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
    SourceId,
    VersionRef,
)
from ai_trading_lab.domain.public_signals import (
    AcquisitionMetadata,
    DisclosureDocument,
    DisclosureKind,
    DocumentTimeline,
    EarningsCalendarEntry,
    EarningsReleaseTiming,
    EstimateVersion,
    PublicDocumentEnvelope,
    PublicSignalBatch,
    PublicSourceKind,
    PublicSourcePolicy,
    build_exact_content_release_family,
    public_source_policy_definition,
    select_calendar_entry_at,
    select_disclosure_at,
    select_estimate_version_at,
)
from ai_trading_lab.domain.temporal import TimestampQuality, TimestampRole, UtcTimestamp


def _time(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 7, hour, tzinfo=UTC))


def _quality() -> QualityAssessment:
    return QualityAssessment(QualityStatus.ACCEPTED)


def _batch(value: str = "1.25") -> PublicSignalBatch:
    content = b"retained synthetic document"
    policy = PublicSourcePolicy.SYNTHETIC_RETAIN_EXACT_BYTES
    policy_definition = public_source_policy_definition(policy)
    source = SourceReference(
        policy_definition.source_id,
        f"https://{policy_definition.allowed_hosts[0]}/fixture",
    )
    artifact = RawArtifact(
        RawArtifactId("raw-1"),
        ProvenanceId("raw-provenance-1"),
        source,
        ContentIdentity.from_bytes(content),
        Availability(_time(1), TimestampQuality.KNOWN, _time(2)),
        _time(4),
        _quality(),
        content_type="application/xml",
    )
    document = PublicDocumentEnvelope(
        PublicDocumentId("document-1"),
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
        content,
    )
    knowledge = KnowledgeTimeline(
        Availability(_time(1), TimestampQuality.KNOWN, _time(2)), _time(3), _time(4)
    )
    estimate = EstimateVersion(
        EstimateLineageId("estimate-lineage-1"),
        "estimate-1",
        "eps",
        "FY2026Q3",
        Decimal(value),
        document,
        NormalizedProvenance(
            ProvenanceId("estimate-provenance-1"),
            (
                RawArtifactReference(
                    artifact.artifact_id,
                    artifact.content,
                    artifact.availability,
                    artifact.recorded_at,
                ),
            ),
            VersionRef("schema-v1"),
            VersionRef("serialization-v1"),
            VersionRef("normalizer-v1"),
        ),
        knowledge,
        RevisionMetadata(RevisionKind.ORIGINAL, VersionRef("estimate-v1"), None, _time(1)),
        _quality(),
    )
    return PublicSignalBatch(documents=(document,), estimate_versions=(estimate,))


def _exact_content_copy(
    document: PublicDocumentEnvelope, *, suffix: str = "2"
) -> PublicDocumentEnvelope:
    """Create a distinct document/artifact identity with the same exact retained content."""
    return replace(
        document,
        document_id=PublicDocumentId(f"document-syndication-{suffix}"),
        artifact=replace(
            document.artifact,
            artifact_id=RawArtifactId(f"raw-syndication-{suffix}"),
            provenance_id=ProvenanceId(f"raw-syndication-provenance-{suffix}"),
            recorded_at=_time(5),
        ),
        timeline=None,
    )


def _calendar(
    document: PublicDocumentEnvelope,
    *,
    entry_id: str,
    version: str,
    predecessor: str | None = None,
) -> EarningsCalendarEntry:
    knowledge = KnowledgeTimeline(
        Availability(_time(1), TimestampQuality.KNOWN, _time(2)), _time(3), _time(4)
    )
    revision_available_at = _time(1)
    if predecessor is not None:
        knowledge = KnowledgeTimeline(
            Availability(_time(5), TimestampQuality.KNOWN, _time(6)), _time(7), _time(8)
        )
        revision_available_at = _time(5)
    return EarningsCalendarEntry(
        EarningsCalendarEntryId(entry_id),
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
        knowledge,
        RevisionMetadata(
            RevisionKind.ORIGINAL if predecessor is None else RevisionKind.CORRECTION,
            VersionRef(version),
            None if predecessor is None else VersionRef(predecessor),
            revision_available_at,
        ),
        _quality(),
    )


def _disclosure(document: PublicDocumentEnvelope, *, disclosure_id: str) -> DisclosureDocument:
    return DisclosureDocument(
        DisclosureDocumentId(disclosure_id),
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
        KnowledgeTimeline(
            Availability(_time(1), TimestampQuality.KNOWN, _time(2)), _time(3), _time(4)
        ),
        RevisionMetadata(RevisionKind.ORIGINAL, VersionRef("disclosure-v1"), None, _time(1)),
        _quality(),
    )


def _rewrite_single_capture(
    metadata_path: Path, mutate_entries: Callable[[list[dict[str, object]]], None]
) -> None:
    """Rewrite one test-only capture while preserving canonical frame integrity evidence."""
    payloads = [json.loads(line) for line in metadata_path.read_text().splitlines()]
    assert payloads[0]["kind"] == "capture_start"
    assert payloads[-1]["kind"] == "capture_commit"
    entries = payloads[1:-1]
    mutate_entries(entries)
    encoded_entries = tuple(
        json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        for item in entries
    )
    digest = hashlib.sha256(b"".join(item + b"\n" for item in encoded_entries)).hexdigest()
    capture_id = f"capture-{digest}"
    for frame in (payloads[0], payloads[-1]):
        frame["id"] = capture_id
        frame["data"] = {"entry_count": len(entries), "entries_digest": digest}
    metadata_path.write_text(
        "\n".join(
            json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            for item in payloads
        )
        + "\n"
    )


class CapturedAdapter:
    def __init__(self, result: PublicSignalAcquisitionResult) -> None:
        self._result = result

    def acquire(self, request: PublicSignalAcquisitionRequest) -> PublicSignalAcquisitionResult:
        del request
        return self._result


def test_one_shot_capture_stores_retained_bytes_and_reopens_complete_history(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata" / "signals.jsonl"
    metadata = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    batch = _batch()
    request = PublicSignalAcquisitionRequest(
        batch.documents[0].artifact.source, batch.documents[0].source_kind, _time(0)
    )
    result = PublicSignalAcquisitionResult(
        batch.documents[0].artifact.source.source_id,
        batch.documents[0].source_kind,
        AcquisitionState.CAPTURED,
        batch,
    )

    received = AcquireAndRecordPublicSignals(metadata, byte_store).execute(
        CapturedAdapter(result), request
    )

    assert received is result
    assert byte_store.get(batch.documents[0].artifact.content) == batch.documents[0].raw_bytes
    reopened = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    cutoff = KnowledgeCutoffs(_time(4), _time(4), _time(4), _time(4), _time(4))
    assert reopened.estimate_versions(EstimateLineageId("estimate-lineage-1"), cutoff) == (
        batch.estimate_versions[0],
    )


def test_append_only_store_preserves_duplicate_estimate_version_identity_as_a_conflict(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    store = LocalAppendOnlyPublicSignalMetadataStore(tmp_path / "metadata.jsonl", byte_store)
    original = _batch("1.25")
    conflicting = _batch("1.35")
    store.append(original)
    store.append(conflicting)

    cutoffs = KnowledgeCutoffs(_time(4), _time(4), _time(4), _time(4), _time(4))
    visible = store.estimate_versions(EstimateLineageId("estimate-lineage-1"), cutoffs)
    selection = select_estimate_version_at(visible, cutoffs)
    assert len(visible) == 2
    assert selection.estimate is None
    assert selection.unresolved_conflict is not None


def test_store_preserves_byte_identical_duplicate_estimate_observations_across_reopen(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    store = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    original = _batch().estimate_versions[0]
    duplicate_batch = PublicSignalBatch(
        documents=(original.document,), estimate_versions=(original,)
    )
    cutoffs = KnowledgeCutoffs(_time(4), _time(4), _time(4), _time(4), _time(4))

    store.append(duplicate_batch)
    store.append(duplicate_batch)
    before_reopen = store.estimate_versions(original.lineage_id, cutoffs)
    before_selection = select_estimate_version_at(before_reopen, cutoffs)

    assert before_reopen == (original, original)
    assert before_selection.estimate is None
    assert before_selection.unresolved_conflict is not None

    reopened = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    after_reopen = reopened.estimate_versions(original.lineage_id, cutoffs)
    after_selection = select_estimate_version_at(after_reopen, cutoffs)

    assert after_reopen == before_reopen
    assert after_selection == before_selection
    estimate_record_ids = [
        payload["id"]
        for payload in (json.loads(line) for line in metadata_path.read_text().splitlines())
        if payload["kind"] == "estimate"
    ]
    assert len(estimate_record_ids) == len(set(estimate_record_ids)) == 2


def test_store_serializes_independent_instances_and_fails_closed_when_locked(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    first = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    second = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    first.append(_batch("1.25"))
    committed_before_contention = metadata_path.read_bytes()
    cutoffs = KnowledgeCutoffs(_time(4), _time(4), _time(4), _time(4), _time(4))

    lock_descriptor = os.open(second._lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with pytest.raises(RuntimeError, match="already locked"):
            second.append(_batch("1.35"))
        with pytest.raises(RuntimeError, match="already locked"):
            second.estimate_versions(EstimateLineageId("estimate-lineage-1"), cutoffs)
        assert metadata_path.read_bytes() == committed_before_contention
    finally:
        os.close(lock_descriptor)
        second._lock_path.unlink()

    second.append(_batch("1.35"))
    reopened = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    visible = reopened.estimate_versions(EstimateLineageId("estimate-lineage-1"), cutoffs)
    selection = select_estimate_version_at(visible, cutoffs)

    assert visible == (_batch("1.25").estimate_versions[0], _batch("1.35").estimate_versions[0])
    assert selection.estimate is None
    assert selection.unresolved_conflict is not None


def test_store_reloads_every_query_after_another_instance_appends_conflicts(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    first = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    document = _batch().documents[0]
    estimate = _batch("1.25").estimate_versions[0]
    calendar = _calendar(document, entry_id="calendar-record-1", version="calendar-v1")
    disclosure = _disclosure(document, disclosure_id="disclosure-record-1")
    initial = PublicSignalBatch(
        documents=(document,),
        calendar_entries=(calendar,),
        estimate_versions=(estimate,),
        disclosures=(disclosure,),
    )
    first.append(initial)
    second = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    conflicting_estimate = _batch("1.35").estimate_versions[0]
    conflicting_calendar = _calendar(document, entry_id="calendar-record-2", version="calendar-v1")
    conflicting_disclosure = _disclosure(document, disclosure_id="disclosure-record-2")
    second.append(
        PublicSignalBatch(
            documents=(document,),
            calendar_entries=(conflicting_calendar,),
            estimate_versions=(conflicting_estimate,),
            disclosures=(conflicting_disclosure,),
        )
    )

    cutoffs = KnowledgeCutoffs(_time(4), _time(4), _time(4), _time(4), _time(4))
    estimates = first.estimate_versions(estimate.lineage_id, cutoffs)
    calendars = first.calendar_entries(calendar.lineage_id, cutoffs)
    disclosures = first.disclosure_versions(disclosure.lineage_id, cutoffs)

    assert estimates == (estimate, conflicting_estimate)
    assert calendars == (calendar, conflicting_calendar)
    assert disclosures == (disclosure, conflicting_disclosure)
    assert select_estimate_version_at(estimates, cutoffs).unresolved_conflict is not None
    assert select_calendar_entry_at(calendars, cutoffs).unresolved_conflict is not None
    assert select_disclosure_at(disclosures, cutoffs).unresolved_conflict is not None


@pytest.mark.parametrize("existing_log", (False, True), ids=("creation", "append"))
def test_store_requires_file_then_directory_fsync_for_metadata_log_creation_and_append(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing_log: bool
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata" / "signals.jsonl"
    store = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    if existing_log:
        store.append(_batch("1.25"))
    original_fsync = os.fsync
    metadata_file_fsynced = False
    directory_sync_attempted_after_file = False

    def fail_directory_sync_after_file(descriptor: int) -> None:
        nonlocal metadata_file_fsynced, directory_sync_attempted_after_file
        descriptor_stat = os.fstat(descriptor)
        if (
            stat.S_ISREG(descriptor_stat.st_mode)
            and metadata_path.exists()
            and descriptor_stat.st_ino == metadata_path.stat().st_ino
        ):
            metadata_file_fsynced = True
        elif stat.S_ISDIR(descriptor_stat.st_mode) and metadata_file_fsynced:
            directory_sync_attempted_after_file = True
            raise OSError(errno.EIO, "injected metadata-directory failure")
        original_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", fail_directory_sync_after_file)

    with pytest.raises(RuntimeError, match="directory fsync"):
        store.append(_batch("1.35" if existing_log else "1.25"))

    assert metadata_path.exists()
    assert metadata_file_fsynced
    assert directory_sync_attempted_after_file


def test_store_invalidates_history_after_post_write_directory_fsync_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    store = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    original = _batch("1.25")
    conflicting = _batch("1.35")
    store.append(original)
    original_fsync = os.fsync
    metadata_file_fsynced = False
    failure_injected = False

    def fail_one_directory_sync_after_file(descriptor: int) -> None:
        nonlocal metadata_file_fsynced, failure_injected
        descriptor_stat = os.fstat(descriptor)
        if (
            stat.S_ISREG(descriptor_stat.st_mode)
            and metadata_path.exists()
            and descriptor_stat.st_ino == metadata_path.stat().st_ino
        ):
            metadata_file_fsynced = True
        elif (
            stat.S_ISDIR(descriptor_stat.st_mode) and metadata_file_fsynced and not failure_injected
        ):
            failure_injected = True
            raise OSError(errno.EIO, "injected metadata-directory failure")
        original_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", fail_one_directory_sync_after_file)

    with pytest.raises(RuntimeError, match="directory fsync"):
        store.append(conflicting)

    assert metadata_file_fsynced
    assert failure_injected
    assert store._requires_validated_reload
    assert store._estimates == []
    monkeypatch.setattr(os, "fsync", original_fsync)

    cutoffs = KnowledgeCutoffs(_time(4), _time(4), _time(4), _time(4), _time(4))
    visible = store.estimate_versions(original.estimate_versions[0].lineage_id, cutoffs)

    assert visible == (original.estimate_versions[0], conflicting.estimate_versions[0])
    assert not store._requires_validated_reload


def test_rate_limited_results_fail_closed_when_they_carry_captured_data() -> None:
    with pytest.raises(ValueError, match="must not contain"):
        PublicSignalAcquisitionResult(
            SourceId("sec-edgar"),
            PublicSourceKind.SEC_EDGAR,
            AcquisitionState.RATE_LIMITED,
            _batch(),
            _time(1),
        )


def test_capture_rejects_document_source_mismatch_before_writing_any_metadata(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    metadata = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    batch = _batch()
    request = PublicSignalAcquisitionRequest(
        SourceReference(SourceId("issuer-ir"), "https://ir.example.test/releases"),
        PublicSourceKind.SEC_EDGAR,
        _time(0),
    )
    result = PublicSignalAcquisitionResult(
        SourceId("issuer-ir"), PublicSourceKind.SEC_EDGAR, AcquisitionState.CAPTURED, batch
    )

    with pytest.raises(ValueError, match="captured document envelopes"):
        AcquireAndRecordPublicSignals(metadata, byte_store).execute(
            CapturedAdapter(result), request
        )
    assert not metadata_path.exists()


def test_store_writes_retained_bytes_before_direct_metadata_append_and_reopens_timeline(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    store = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    batch = _batch()
    document = batch.documents[0]
    assert document.timeline is not None
    timeline = replace(
        document.timeline,
        facts=(
            *document.timeline.facts,
            TimestampFact(TimestampRole.FIRST_SEEN_AT, _time(2), TimestampQuality.INFERRED),
            TimestampFact(TimestampRole.ALERTED_AT, _time(5), TimestampQuality.KNOWN),
        ),
    )
    document = replace(document, timeline=timeline)
    estimate = replace(batch.estimate_versions[0], document=document)
    batch = PublicSignalBatch(documents=(document,), estimate_versions=(estimate,))

    store.append(batch)

    assert byte_store.get(document.artifact.content) == document.raw_bytes
    assert b"retained synthetic document" not in metadata_path.read_bytes()
    reopened = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    cutoff = KnowledgeCutoffs(_time(4), _time(4), _time(4), _time(4), _time(4))
    reopened_estimate = reopened.estimate_versions(estimate.lineage_id, cutoff)[0]
    assert reopened_estimate.document.timeline == timeline


def test_store_reopens_exact_release_family_members_after_deduplicating_retained_bytes(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    document = _batch().documents[0]
    duplicate = replace(document, document_id=PublicDocumentId("document-2"))
    family = build_exact_content_release_family(
        ReleaseFamilyId("release-family-1"), (document, duplicate), _time(4)
    )
    batch = PublicSignalBatch(documents=(document, duplicate), release_families=(family,))

    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(batch)

    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    assert b'"release_family_membership"' in metadata_path.read_bytes()


def test_store_rejects_a_second_release_family_for_existing_content_identity(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    document = _batch().documents[0]
    duplicate = replace(document, document_id=PublicDocumentId("document-2"))
    original_family = build_exact_content_release_family(
        ReleaseFamilyId("release-family-1"), (document, duplicate), _time(4)
    )
    conflicting_family = build_exact_content_release_family(
        ReleaseFamilyId("release-family-2"), (document, duplicate), _time(4)
    )
    store = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    store.append(
        PublicSignalBatch(documents=(document, duplicate), release_families=(original_family,))
    )

    reopened = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    with pytest.raises(ValueError, match="exact content identity"):
        reopened.append(
            PublicSignalBatch(
                documents=(document, duplicate), release_families=(conflicting_family,)
            )
        )

    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)


def test_store_appends_and_reopens_duplicate_estimate_versions_as_a_conflict(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    original = _batch().estimate_versions[0]
    duplicate_version = replace(original, value=Decimal("1.30"))
    batch = PublicSignalBatch(
        documents=(original.document,), estimate_versions=(original, duplicate_version)
    )

    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(batch)

    reopened = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    cutoffs = KnowledgeCutoffs(_time(4), _time(4), _time(4), _time(4), _time(4))
    visible = reopened.estimate_versions(original.lineage_id, cutoffs)
    selection = select_estimate_version_at(visible, cutoffs)
    assert visible == (original, duplicate_version)
    assert selection.estimate is None
    assert selection.unresolved_conflict is not None
    assert b'"estimate-lineage-1:estimate-v1:' in metadata_path.read_bytes()


def test_store_preserves_missing_branch_and_cycle_estimate_topologies(tmp_path: Path) -> None:
    original = _batch().estimate_versions[0]
    revised_knowledge = KnowledgeTimeline(
        Availability(_time(5), TimestampQuality.KNOWN, _time(6)), _time(7), _time(8)
    )

    def revised(version: str, predecessor: str) -> EstimateVersion:
        return replace(
            original,
            knowledge=revised_knowledge,
            revision=RevisionMetadata(
                RevisionKind.CORRECTION,
                VersionRef(version),
                VersionRef(predecessor),
                _time(5),
            ),
        )

    scenarios = (
        (revised("estimate-v2", "missing-v1"),),
        (
            original,
            revised("estimate-v2", "estimate-v1"),
            revised("estimate-v3", "estimate-v1"),
        ),
        (
            revised("estimate-v2", "estimate-v3"),
            revised("estimate-v3", "estimate-v2"),
        ),
    )
    cutoffs = KnowledgeCutoffs(_time(8), _time(8), _time(8), _time(8), _time(8))
    for index, versions in enumerate(scenarios):
        byte_store = FilesystemContentAddressedByteStore(tmp_path / f"bytes-{index}")
        metadata_path = tmp_path / f"metadata-{index}.jsonl"
        LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(
            PublicSignalBatch(documents=(original.document,), estimate_versions=versions)
        )

        visible = LocalAppendOnlyPublicSignalMetadataStore(
            metadata_path, byte_store
        ).estimate_versions(original.lineage_id, cutoffs)
        selection = select_estimate_version_at(visible, cutoffs)
        assert visible == versions
        assert selection.estimate is None
        assert selection.unresolved_conflict is not None


def test_application_surface_contains_no_order_or_recommendation_operation() -> None:
    assert not any(
        marker in name.casefold()
        for name in vars(AcquireAndRecordPublicSignals)
        for marker in ("order", "recommend", "execute_order", "trade")
    )


def test_append_and_reopen_preserve_duplicate_calendar_version_as_a_conflict(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    document = _batch().documents[0]
    original = _calendar(document, entry_id="calendar-record-1", version="calendar-v1")
    duplicate_version = replace(
        original,
        entry_id=EarningsCalendarEntryId("calendar-record-2"),
    )
    batch = PublicSignalBatch(documents=(document,), calendar_entries=(original, duplicate_version))

    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(batch)

    reopened = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    cutoffs = KnowledgeCutoffs(_time(4), _time(4), _time(4), _time(4), _time(4))
    visible = reopened.calendar_entries(EarningsCalendarLineageId("calendar-lineage-1"), cutoffs)
    selection = select_calendar_entry_at(visible, cutoffs)
    assert visible == (original, duplicate_version)
    assert selection.entry is None
    assert selection.unresolved_conflict is not None
    assert b'"calendar-record-1"' in metadata_path.read_bytes()
    assert b'"calendar-record-2"' in metadata_path.read_bytes()


def test_append_and_reopen_enforce_the_same_raw_artifact_reference_closure(tmp_path: Path) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    store = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    batch = _batch()
    document = batch.documents[0]
    store.append(batch)
    conflicting_document = replace(
        document,
        document_id=PublicDocumentId("document-2"),
        artifact=replace(
            document.artifact,
            recorded_at=_time(5),
        ),
        timeline=None,
    )

    with pytest.raises(ValueError, match="exactly one complete immutable payload"):
        store.append(PublicSignalBatch(documents=(conflicting_document,)))

    payloads = [json.loads(line) for line in metadata_path.read_text().splitlines()]
    estimate = next(payload for payload in payloads if payload["kind"] == "estimate")
    estimate["data"]["provenance"]["raw_artifacts"][0]["availability"]["source_available_at"] = (
        _time(0).value.isoformat()
    )
    metadata_path.write_text(
        "\n".join(
            json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            for payload in payloads
        )
        + "\n"
    )

    with pytest.raises(ValueError, match="capture commit"):
        LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)


@pytest.mark.parametrize(
    "changed_field",
    ("source", "provenance", "quality", "timestamps"),
)
def test_store_rejects_every_full_raw_artifact_identity_change(
    tmp_path: Path, changed_field: str
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    store = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    original = _batch().documents[0]
    store.append(PublicSignalBatch(documents=(original,)))
    artifact = original.artifact
    acquisition = original.acquisition
    if changed_field == "source":
        source = SourceReference(
            artifact.source.source_id,
            "https://exact-bytes.synthetic.test/another-fixture",
        )
        artifact = replace(artifact, source=source)
        acquisition = replace(acquisition, final_source=source)
    elif changed_field == "provenance":
        artifact = replace(artifact, provenance_id=ProvenanceId("raw-provenance-2"))
    elif changed_field == "quality":
        artifact = replace(
            artifact,
            quality=QualityAssessment(
                QualityStatus.UNCERTAIN,
                (
                    QualityFinding(
                        "raw-fixture-warning",
                        QualitySeverity.WARNING,
                        "adversarial raw identity fixture",
                    ),
                ),
            ),
        )
    elif changed_field == "timestamps":
        artifact = replace(
            artifact,
            source_timestamps=(
                TimestampFact(
                    TimestampRole.SOURCE_PUBLISHED_AT,
                    _time(1),
                    TimestampQuality.KNOWN,
                ),
            ),
        )
    conflicting = replace(
        original,
        document_id=PublicDocumentId(f"document-{changed_field}"),
        artifact=artifact,
        acquisition=acquisition,
        timeline=None,
    )

    with pytest.raises(ValueError, match="exactly one complete immutable payload"):
        store.append(PublicSignalBatch(documents=(conflicting,)))


def test_store_rejects_an_unterminated_nonempty_jsonl_tail_before_append_or_reopen(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    store = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    store.append(_batch())
    truncated = metadata_path.read_bytes() + b'{"kind":"document"'
    metadata_path.write_bytes(truncated)

    with pytest.raises(ValueError, match="unterminated nonempty tail"):
        store.append(PublicSignalBatch())
    assert metadata_path.read_bytes() == truncated
    with pytest.raises(ValueError, match="unterminated nonempty tail"):
        LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    assert metadata_path.read_bytes() == truncated


def test_store_rejects_a_complete_line_interrupted_capture_without_retaining_it(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(_batch())
    original = metadata_path.read_bytes()
    original_lines = [json.loads(line) for line in original.splitlines()]
    start = {
        "schema_version": 1,
        "kind": "capture_start",
        "id": "capture-interrupted-fixture",
        "data": {"entry_count": 2, "entries_digest": "0" * 64},
    }
    complete_entry = next(item for item in original_lines if item["kind"] == "document")
    interrupted = (
        original
        + json.dumps(start, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
            "ascii"
        )
        + b"\n"
        + json.dumps(
            complete_entry, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("ascii")
        + b"\n"
    )
    metadata_path.write_bytes(interrupted)

    with pytest.raises(ValueError, match="incomplete capture batch"):
        LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    assert metadata_path.read_bytes() == interrupted


def test_store_rejects_unknown_nested_json_fields_with_a_valid_capture_frame(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(_batch())

    def add_unknown_field(entries: list[dict[str, object]]) -> None:
        entry = entries[0]
        assert isinstance(entry["data"], dict)
        entry["data"]["unexpected"] = "adversarial"

    _rewrite_single_capture(metadata_path, add_unknown_field)

    with pytest.raises(ValueError, match="public document envelope contains unknown fields"):
        LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)


@pytest.mark.parametrize(
    ("entry_kind", "timestamp_field", "missing_evidence"),
    (
        ("calendar_entry", "scheduled_for", "original_text"),
        ("calendar_entry", "scheduled_for", "original_timezone"),
        ("disclosure", "transaction_at", "original_text"),
        ("disclosure", "transaction_at", "original_timezone"),
        ("disclosure", "disclosed_at", "original_text"),
        ("disclosure", "disclosed_at", "original_timezone"),
        ("disclosure", "filing_accepted_at", "original_text"),
        ("disclosure", "filing_accepted_at", "original_timezone"),
    ),
)
def test_store_reopen_rejects_missing_source_timestamp_evidence(
    tmp_path: Path, entry_kind: str, timestamp_field: str, missing_evidence: str
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    document = _batch().documents[0]
    calendar = _calendar(document, entry_id="calendar-record-1", version="calendar-v1")
    disclosure = _disclosure(document, disclosure_id="disclosure-record-1")
    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(
        PublicSignalBatch(
            documents=(document,), calendar_entries=(calendar,), disclosures=(disclosure,)
        )
    )

    def remove_source_evidence(entries: list[dict[str, object]]) -> None:
        entry = next(entry for entry in entries if entry["kind"] == entry_kind)
        assert isinstance(entry["data"], dict)
        timestamp = entry["data"][timestamp_field]
        assert isinstance(timestamp, dict)
        timestamp[missing_evidence] = None

    _rewrite_single_capture(metadata_path, remove_source_evidence)

    with pytest.raises(ValueError, match="original source text and timezone evidence"):
        LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)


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
def test_store_reopen_rejects_document_only_m4_timestamp_without_original_evidence(
    tmp_path: Path, role: TimestampRole, missing_evidence: str
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    document = _batch().documents[0]
    assert document.timeline is not None
    document = replace(
        document,
        timeline=DocumentTimeline(
            (
                *document.timeline.facts,
                TimestampFact(
                    role,
                    _time(2),
                    TimestampQuality.KNOWN,
                    "source timestamp",
                    "UTC",
                ),
            )
        ),
    )
    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(
        PublicSignalBatch(documents=(document,))
    )

    def remove_source_evidence(entries: list[dict[str, object]]) -> None:
        entry = next(entry for entry in entries if entry["kind"] == "document")
        assert isinstance(entry["data"], dict)
        timeline = entry["data"]["timeline"]
        assert isinstance(timeline, dict)
        facts = timeline["facts"]
        assert isinstance(facts, list)
        fact = next(fact for fact in facts if fact["role"] == role.value)
        assert isinstance(fact, dict)
        fact[missing_evidence] = None

    _rewrite_single_capture(metadata_path, remove_source_evidence)

    with pytest.raises(ValueError, match="original source text and timezone evidence"):
        LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)


def test_store_retains_provenance_only_raw_reference_closure_across_reopen(tmp_path: Path) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    batch = _batch()
    estimate = batch.estimate_versions[0]
    provenance_only = RawArtifactReference(
        RawArtifactId("provenance-only-raw"),
        ContentIdentity.from_bytes(b"provenance-only fixture"),
        Availability(_time(1), TimestampQuality.KNOWN, _time(2)),
        _time(4),
    )
    original = replace(
        estimate,
        provenance=replace(
            estimate.provenance,
            raw_artifacts=(*estimate.provenance.raw_artifacts, provenance_only),
        ),
    )
    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(
        PublicSignalBatch(documents=(original.document,), estimate_versions=(original,))
    )
    reopened = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    later_knowledge = KnowledgeTimeline(
        Availability(_time(5), TimestampQuality.KNOWN, _time(6)), _time(7), _time(8)
    )
    conflicting_reference = replace(provenance_only, recorded_at=_time(5))
    conflicting = replace(
        original,
        value=Decimal("1.30"),
        provenance=replace(
            original.provenance,
            raw_artifacts=(
                RawArtifactReference.from_artifact(original.document.artifact),
                conflicting_reference,
            ),
        ),
        knowledge=later_knowledge,
        revision=RevisionMetadata(
            RevisionKind.CORRECTION,
            VersionRef("estimate-v2"),
            VersionRef("estimate-v1"),
            _time(5),
        ),
    )

    with pytest.raises(ValueError, match="exactly one complete immutable reference"):
        reopened.append(
            PublicSignalBatch(documents=(conflicting.document,), estimate_versions=(conflicting,))
        )


def test_store_extends_one_global_release_family_with_later_syndication_copy(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    document = _batch().documents[0]
    family_id = ReleaseFamilyId("release-family-1")
    first_family = build_exact_content_release_family(family_id, (document,), _time(4))
    store = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    store.append(PublicSignalBatch(documents=(document,), release_families=(first_family,)))

    later_artifact = replace(
        document.artifact,
        artifact_id=RawArtifactId("raw-syndication-2"),
        provenance_id=ProvenanceId("raw-syndication-provenance-2"),
        recorded_at=_time(5),
    )
    later_copy = replace(
        document,
        document_id=PublicDocumentId("document-syndication-2"),
        artifact=later_artifact,
        timeline=None,
    )
    later_family = build_exact_content_release_family(family_id, (later_copy,), _time(5))
    reopened = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    reopened.append(PublicSignalBatch(documents=(later_copy,), release_families=(later_family,)))

    members = [
        payload
        for payload in (json.loads(line) for line in metadata_path.read_text().splitlines())
        if payload["kind"] == "release_family_membership"
    ]
    assert {member["id"] for member in members} == {
        "release-family-1:document-1",
        "release-family-1:document-syndication-2",
    }
    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)

    competing = build_exact_content_release_family(
        ReleaseFamilyId("release-family-2"), (later_copy,), _time(5)
    )
    with pytest.raises(ValueError, match="exact content identity"):
        reopened.append(PublicSignalBatch(documents=(later_copy,), release_families=(competing,)))


def test_store_auto_associates_an_omitted_family_for_known_exact_content(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    document = _batch().documents[0]
    family_id = ReleaseFamilyId("release-family-1")
    first_family = build_exact_content_release_family(family_id, (document,), _time(4))
    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(
        PublicSignalBatch(documents=(document,), release_families=(first_family,))
    )

    later_artifact = replace(
        document.artifact,
        artifact_id=RawArtifactId("raw-syndication-2"),
        provenance_id=ProvenanceId("raw-syndication-provenance-2"),
        recorded_at=_time(5),
    )
    later_copy = replace(
        document,
        document_id=PublicDocumentId("document-syndication-2"),
        artifact=later_artifact,
        timeline=None,
    )
    reopened = LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
    reopened.append(PublicSignalBatch(documents=(later_copy,)))

    memberships = [
        payload
        for payload in (json.loads(line) for line in metadata_path.read_text().splitlines())
        if payload["kind"] == "release_family_membership"
    ]
    assert {
        (membership["data"]["family_id"], membership["data"]["member_document"]["document_id"])
        for membership in memberships
    } == {
        ("release-family-1", "document-1"),
        ("release-family-1", "document-syndication-2"),
    }

    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)


def test_store_atomically_associates_a_later_standalone_exact_content_copy(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    original = _batch().documents[0]
    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(
        PublicSignalBatch(documents=(original,))
    )

    later_copy = _exact_content_copy(original)
    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(
        PublicSignalBatch(documents=(later_copy,))
    )

    payloads = [json.loads(line) for line in metadata_path.read_text().splitlines()]
    deterministic_id = f"exact-content-sha256-{original.artifact.content.content_hash.digest}"
    memberships = [
        payload for payload in payloads if payload["kind"] == "release_family_membership"
    ]
    assert {
        (membership["id"], membership["data"]["member_document"]["document_id"])
        for membership in memberships
    } == {
        (f"{deterministic_id}:document-1", "document-1"),
        (f"{deterministic_id}:document-syndication-2", "document-syndication-2"),
    }
    assert [payload["id"] for payload in payloads if payload["kind"] == "document"] == [
        "document-1",
        "document-syndication-2",
    ]

    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)


def test_store_associates_duplicate_exact_content_documents_in_one_append(tmp_path: Path) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    original = _batch().documents[0]
    duplicate = _exact_content_copy(original)

    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(
        PublicSignalBatch(documents=(original, duplicate))
    )

    deterministic_id = f"exact-content-sha256-{original.artifact.content.content_hash.digest}"
    memberships = [
        payload
        for payload in (json.loads(line) for line in metadata_path.read_text().splitlines())
        if payload["kind"] == "release_family_membership"
    ]
    assert {membership["id"] for membership in memberships} == {
        f"{deterministic_id}:document-1",
        f"{deterministic_id}:document-syndication-2",
    }

    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)


def test_store_reopen_rejects_duplicate_exact_content_documents_without_membership(
    tmp_path: Path,
) -> None:
    byte_store = FilesystemContentAddressedByteStore(tmp_path / "bytes")
    metadata_path = tmp_path / "metadata.jsonl"
    second_metadata_path = tmp_path / "second-metadata.jsonl"
    original = _batch().documents[0]
    duplicate = _exact_content_copy(original)
    LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store).append(
        PublicSignalBatch(documents=(original,))
    )
    LocalAppendOnlyPublicSignalMetadataStore(second_metadata_path, byte_store).append(
        PublicSignalBatch(documents=(duplicate,))
    )
    malformed = metadata_path.read_bytes() + second_metadata_path.read_bytes()
    metadata_path.write_bytes(malformed)

    with pytest.raises(ValueError, match="duplicate exact-content documents"):
        LocalAppendOnlyPublicSignalMetadataStore(metadata_path, byte_store)
