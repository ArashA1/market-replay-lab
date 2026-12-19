"""Append-only local JSONL metadata storage for immutable M4 public-signal records."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from ai_trading_lab.application.ports.data import ContentAddressedByteStore
from ai_trading_lab.application.ports.public_signals import PublicSignalMetadataStore
from ai_trading_lab.domain.data import (
    Availability,
    ContentHash,
    ContentHashAlgorithm,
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
    RawRetentionMode,
    ReleaseFamily,
    validate_raw_artifact_reference_closure,
    validate_release_family_content_closure,
    visible_calendar_entries,
    visible_disclosures,
    visible_estimate_versions,
)
from ai_trading_lab.domain.temporal import TimestampQuality, TimestampRole, UtcTimestamp

type _StoredPublicSignalRecord = (
    EstimateVersion | EarningsCalendarEntry | DisclosureDocument | ReleaseFamily | None
)
type _PendingCaptureEntry = tuple[tuple[str, str], object, bytes]

_METADATA_SCHEMA_VERSION = 1
_ENTRY_KINDS = frozenset(
    {"document", "calendar_entry", "estimate", "release_family_membership", "disclosure"}
)
_FRAME_KINDS = frozenset({"capture_start", "capture_commit"})


@dataclass(slots=True)
class _OpenCapture:
    capture_id: str
    entry_count: int
    entries_digest: str
    entries: list[_PendingCaptureEntry]


class LocalAppendOnlyPublicSignalMetadataStore(PublicSignalMetadataStore):
    """Persist canonical metadata records without overwriting versions or retaining byte payloads.

    Exact document bytes remain the responsibility of the generic content-addressed byte store.
    This log contains only permitted metadata, content identities, source references, quality, and
    time evidence.  Existing records are verified before a new line is appended; a conflicting
    reuse of an immutable identity fails closed.
    """

    def __init__(
        self, path: Path, raw_content_store: ContentAddressedByteStore | None = None
    ) -> None:
        if not isinstance(path, Path):
            raise TypeError("path must be a pathlib.Path")
        if raw_content_store is not None and not isinstance(
            raw_content_store, ContentAddressedByteStore
        ):
            raise TypeError("raw_content_store must implement ContentAddressedByteStore or be None")
        self._path = path.resolve(strict=False)
        self._raw_content_store = raw_content_store
        self._records: dict[tuple[str, str], bytes] = {}
        self._documents: dict[PublicDocumentId, PublicDocumentEnvelope] = {}
        self._raw_artifacts: dict[RawArtifactId, RawArtifact] = {}
        self._raw_artifact_references: dict[RawArtifactId, RawArtifactReference] = {}
        self._release_families: dict[ReleaseFamilyId, ReleaseFamily] = {}
        self._capture_frames: set[str] = set()
        self._estimate_observation_counts: dict[str, int] = {}
        self._estimates: list[EstimateVersion] = []
        self._calendar_entries: list[EarningsCalendarEntry] = []
        self._disclosures: list[DisclosureDocument] = []
        self._requires_validated_reload = False
        self._metadata_write_started = False
        self._lock_path = self._path.with_name(f"{self._path.name}.append.lock")
        with self._append_lock():
            self._reload_existing()

    def append(self, batch: PublicSignalBatch) -> None:
        """Append every immutable record in *batch*, rejecting a conflicting identity reuse."""
        if not isinstance(batch, PublicSignalBatch):
            raise TypeError("batch must be a PublicSignalBatch")
        self._metadata_write_started = False
        try:
            with self._append_lock():
                self._reload_existing()
                self._append_locked(batch)
        except Exception:
            if self._metadata_write_started:
                self._invalidate_after_durability_failure()
            raise
        finally:
            self._metadata_write_started = False

    def _append_locked(self, batch: PublicSignalBatch) -> None:
        """Append one complete capture while the process-wide metadata lock is held."""
        self._reject_unterminated_nonempty_tail()
        _validate_document_identities(self._documents, batch.documents)
        batch = _associate_documents_with_persisted_release_families(
            batch,
            tuple(self._release_families.values()),
            tuple(self._documents.values()),
        )
        observation_counts = dict(self._estimate_observation_counts)
        records = _batch_records(batch, observation_counts)
        additions: list[
            tuple[
                tuple[str, str],
                bytes,
                _StoredPublicSignalRecord,
            ]
        ] = []
        seen: dict[tuple[str, str], bytes] = {}
        for key, payload, estimate in records:
            if key in seen and seen[key] != payload:
                raise ValueError(
                    "batch reuses an immutable metadata identity with different content"
                )
            seen[key] = payload
            existing = self._records.get(key)
            if existing is None:
                additions.append((key, payload, estimate))
            elif existing != payload:
                raise ValueError("metadata identity is already recorded with different content")
        prospective_artifacts = validate_raw_artifact_reference_closure(
            batch.documents,
            batch.estimate_versions,
            tuple(self._raw_artifacts.values()),
            tuple(self._raw_artifact_references.values()),
        )
        prospective_families = validate_release_family_content_closure(
            batch.release_families,
            tuple(self._release_families.values()),
        )
        prospective_documents = dict(self._documents)
        _commit_document_identities(prospective_documents, batch.documents)
        _validate_exact_content_release_family_membership(
            tuple(prospective_documents.values()), prospective_families
        )
        if not additions:
            return
        self._persist_retained_document_bytes(batch.documents)
        self._ensure_directory(self._path.parent)
        self._reject_unterminated_nonempty_tail()
        capture_id, start, commit = _build_capture_frames(
            tuple(payload for _, payload, _ in additions)
        )
        framed_capture = b"".join(
            (start, b"\n", *(payload + b"\n" for _, payload, _ in additions), commit, b"\n")
        )
        self._write_framed_capture(framed_capture)
        for key, payload, record in additions:
            self._records[key] = payload
            if isinstance(record, EstimateVersion):
                self._estimates.append(record)
                self._record_estimate_observation(record)
            elif isinstance(record, EarningsCalendarEntry):
                self._calendar_entries.append(record)
            elif isinstance(record, DisclosureDocument):
                self._disclosures.append(record)
        _commit_document_identities(self._documents, batch.documents)
        self._raw_artifacts = _merge_raw_artifacts(
            tuple(self._raw_artifacts.values()), batch.documents
        )
        self._raw_artifact_references = {
            reference.artifact_id: reference for reference in prospective_artifacts
        }
        self._release_families = {family.family_id: family for family in prospective_families}
        self._capture_frames.add(capture_id)

    @contextmanager
    def _append_lock(self) -> Iterator[None]:
        """Serialize whole capture frames and read snapshots across local store instances/processes.

        ``O_EXCL`` is the portable local-filesystem primitive used here.  Contention, an
        unsupported primitive, or a stale lock fails closed rather than allowing a best-effort
        append that could interleave a start frame, records, and commit frame.
        """
        self._ensure_directory(self._path.parent)
        try:
            descriptor = os.open(
                self._lock_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
        except FileExistsError as error:
            raise RuntimeError(
                "metadata store is already locked by another process or an unresolved prior writer"
            ) from error
        except OSError as error:
            raise RuntimeError(
                "metadata append requires portable exclusive local-filesystem lock support"
            ) from error
        try:
            yield
        finally:
            try:
                os.close(descriptor)
            finally:
                try:
                    self._lock_path.unlink()
                except FileNotFoundError as error:
                    raise RuntimeError("metadata append lock disappeared before release") from error
                self._fsync_directory(self._path.parent)

    def _reload_existing(self) -> None:
        """Rebuild state under the local lock before any append or query can use it."""
        self._clear_loaded_state()
        try:
            self._load_existing()
        except Exception:
            self._invalidate_after_durability_failure()
            raise
        self._requires_validated_reload = False

    def _clear_loaded_state(self) -> None:
        """Discard every cache that could otherwise outlive a failed or external write."""
        self._records.clear()
        self._documents.clear()
        self._raw_artifacts.clear()
        self._raw_artifact_references.clear()
        self._release_families.clear()
        self._capture_frames.clear()
        self._estimate_observation_counts.clear()
        self._estimates.clear()
        self._calendar_entries.clear()
        self._disclosures.clear()

    def _invalidate_after_durability_failure(self) -> None:
        """Fail closed until a complete log reload validates a possibly durable capture."""
        self._clear_loaded_state()
        self._requires_validated_reload = True

    def _write_framed_capture(self, framed_capture: bytes) -> None:
        """Append one complete frame, then make both the file and its directory durable."""
        try:
            descriptor = os.open(
                self._path,
                os.O_WRONLY | os.O_APPEND | os.O_CREAT,
                0o600,
            )
        except OSError as error:
            raise RuntimeError("metadata capture cannot be opened for durable append") from error
        try:
            remaining = memoryview(framed_capture)
            while remaining:
                # A failed write or any following durability step may leave a complete capture
                # durable despite its reported failure, so its prior cache cannot be trusted.
                self._metadata_write_started = True
                written = os.write(descriptor, remaining)
                if written <= 0:
                    raise RuntimeError("metadata capture write made no progress")
                remaining = remaining[written:]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        self._fsync_directory(self._path.parent)

    @staticmethod
    def _ensure_directory(directory: Path) -> None:
        """Create metadata parents one component at a time and durably publish each entry."""
        if directory.exists():
            if not directory.is_dir():
                raise ValueError("metadata log path parent must be a directory")
            LocalAppendOnlyPublicSignalMetadataStore._fsync_directory(directory)
            return
        parent = directory.parent
        if parent == directory:
            raise ValueError("metadata log path must have an existing filesystem ancestor")
        LocalAppendOnlyPublicSignalMetadataStore._ensure_directory(parent)
        try:
            directory.mkdir()
        except FileExistsError:
            if not directory.is_dir():
                raise ValueError("metadata log path parent must be a directory") from None
        LocalAppendOnlyPublicSignalMetadataStore._fsync_directory(parent)
        LocalAppendOnlyPublicSignalMetadataStore._fsync_directory(directory)

    @staticmethod
    def _fsync_directory(directory: Path) -> None:
        """Require directory-fsync support; metadata durability cannot be best-effort."""
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        try:
            descriptor = os.open(directory, flags)
        except OSError as error:
            raise RuntimeError(
                "durable metadata storage requires local directory fsync support"
            ) from error
        try:
            os.fsync(descriptor)
        except OSError as error:
            raise RuntimeError("metadata directory fsync failed") from error
        finally:
            os.close(descriptor)

    def _record_estimate_observation(self, estimate: EstimateVersion) -> None:
        identity = _estimate_revision_identity(estimate)
        self._estimate_observation_counts[identity] = (
            self._estimate_observation_counts.get(identity, 0) + 1
        )

    def estimate_versions(
        self, lineage_id: EstimateLineageId, cutoffs: KnowledgeCutoffs
    ) -> tuple[EstimateVersion, ...]:
        """Return the complete persisted visible history, not a mutable current estimate."""
        if not isinstance(lineage_id, EstimateLineageId):
            raise TypeError("lineage_id must be an EstimateLineageId")
        with self._append_lock():
            self._reload_existing()
            return visible_estimate_versions(
                tuple(
                    estimate for estimate in self._estimates if estimate.lineage_id == lineage_id
                ),
                cutoffs,
            )

    def calendar_entries(
        self, lineage_id: EarningsCalendarLineageId, cutoffs: KnowledgeCutoffs
    ) -> tuple[EarningsCalendarEntry, ...]:
        """Return complete visible revisions so domain point-in-time selection can fail closed."""
        if not isinstance(lineage_id, EarningsCalendarLineageId):
            raise TypeError("lineage_id must be an EarningsCalendarLineageId")
        with self._append_lock():
            self._reload_existing()
            return visible_calendar_entries(
                tuple(entry for entry in self._calendar_entries if entry.lineage_id == lineage_id),
                cutoffs,
            )

    def disclosure_versions(
        self, lineage_id: DisclosureLineageId, cutoffs: KnowledgeCutoffs
    ) -> tuple[DisclosureDocument, ...]:
        """Return complete visible revisions so domain point-in-time selection can fail closed."""
        if not isinstance(lineage_id, DisclosureLineageId):
            raise TypeError("lineage_id must be a DisclosureLineageId")
        with self._append_lock():
            self._reload_existing()
            return visible_disclosures(
                tuple(item for item in self._disclosures if item.lineage_id == lineage_id),
                cutoffs,
            )

    def _load_existing(self) -> None:
        if not self._path.exists():
            return
        if not self._path.is_file():
            raise ValueError("metadata log path must be a regular file")
        self._reject_unterminated_nonempty_tail()
        open_capture: _OpenCapture | None = None
        for line_number, line in enumerate(self._path.read_bytes().splitlines(), start=1):
            try:
                payload = json.loads(line.decode("utf-8"))
                canonical = _canonical_bytes(payload)
            except (
                KeyError,
                UnicodeDecodeError,
                TypeError,
                ValueError,
                json.JSONDecodeError,
            ) as error:
                raise ValueError(f"metadata log line {line_number} is invalid") from error
            if line != canonical:
                raise ValueError(f"metadata log line {line_number} is not canonical")
            kind = _payload_kind(payload)
            if kind == "capture_start":
                if open_capture is not None:
                    raise ValueError(
                        "metadata log starts a capture before committing the prior capture"
                    )
                capture_id, entry_count, entries_digest = _capture_start_from_payload(payload)
                if capture_id in self._capture_frames:
                    raise ValueError("metadata log repeats a capture frame identity")
                open_capture = _OpenCapture(capture_id, entry_count, entries_digest, [])
                continue
            if kind == "capture_commit":
                if open_capture is None:
                    raise ValueError("metadata log commits a capture without a start frame")
                capture_id, entry_count, entries_digest = _capture_commit_from_payload(payload)
                actual = _capture_digest(tuple(entry[2] for entry in open_capture.entries))
                if (
                    capture_id != open_capture.capture_id
                    or entry_count != open_capture.entry_count
                    or entries_digest != open_capture.entries_digest
                    or entry_count != len(open_capture.entries)
                    or entries_digest != actual
                ):
                    raise ValueError(
                        "metadata log capture commit does not match its complete entries"
                    )
                for key, entry_payload, entry_bytes in open_capture.entries:
                    self._load_committed_record(key, entry_payload, entry_bytes)
                self._capture_frames.add(capture_id)
                open_capture = None
                continue
            if open_capture is None:
                raise ValueError("metadata log record is not enclosed by a capture frame")
            key = _record_key(payload)
            open_capture.entries.append((key, payload, canonical))
        if open_capture is not None:
            raise ValueError("metadata log has an incomplete capture batch")
        _validate_exact_content_release_family_membership(
            tuple(self._documents.values()), tuple(self._release_families.values())
        )

    def _load_committed_record(
        self, key: tuple[str, str], payload: object, canonical: bytes
    ) -> None:
        """Validate and apply one already-committed record without accepting partial frames."""
        documents, record = _record_values_from_payload(payload, self._raw_content_store)
        _validate_document_identities(self._documents, documents)
        loaded_estimates = () if not isinstance(record, EstimateVersion) else (record,)
        references = validate_raw_artifact_reference_closure(
            documents,
            loaded_estimates,
            tuple(self._raw_artifacts.values()),
            tuple(self._raw_artifact_references.values()),
        )
        families = () if not isinstance(record, ReleaseFamily) else (record,)
        prospective_families = validate_release_family_content_closure(
            families,
            tuple(self._release_families.values()),
        )
        previous = self._records.get(key)
        if previous is not None and previous != canonical:
            raise ValueError("metadata log contains conflicting immutable identities")
        if previous is not None:
            if isinstance(record, EstimateVersion):
                # M4's original deterministic identity format could encode two separately
                # observed byte-identical estimates with the same metadata key.  Retain both
                # observations on reopen so their duplicate revision identity remains an
                # explicit unresolved conflict rather than changing selection after restart.
                self._estimates.append(record)
                self._record_estimate_observation(record)
            return
        self._records[key] = canonical
        _commit_document_identities(self._documents, documents)
        if isinstance(record, EstimateVersion):
            self._estimates.append(record)
            self._record_estimate_observation(record)
        elif isinstance(record, EarningsCalendarEntry):
            self._calendar_entries.append(record)
        elif isinstance(record, DisclosureDocument):
            self._disclosures.append(record)
        self._raw_artifacts = _merge_raw_artifacts(tuple(self._raw_artifacts.values()), documents)
        self._raw_artifact_references = {
            reference.artifact_id: reference for reference in references
        }
        self._release_families = {family.family_id: family for family in prospective_families}

    def _reject_unterminated_nonempty_tail(self) -> None:
        """Fail closed before reopen or append could concatenate a partial JSON record."""
        if not self._path.exists():
            return
        if not self._path.is_file():
            raise ValueError("metadata log path must be a regular file")
        contents = self._path.read_bytes()
        if contents and not contents.endswith(b"\n"):
            raise ValueError("metadata log has an unterminated nonempty tail")

    def _persist_retained_document_bytes(
        self, documents: tuple[PublicDocumentEnvelope, ...]
    ) -> None:
        """Durably retain every permitted byte payload before exposing JSONL metadata."""
        retained = tuple(
            document
            for document in documents
            if document.retention is RawRetentionMode.RETAIN_EXACT_BYTES
        )
        if retained and self._raw_content_store is None:
            raise ValueError(
                "retained public-document metadata requires a content-addressed byte store"
            )
        for document in retained:
            assert document.raw_bytes is not None
            assert self._raw_content_store is not None
            identity = self._raw_content_store.put(document.raw_bytes)
            if identity != document.artifact.content:
                raise ValueError("raw content store returned a mismatched content identity")


def _build_capture_frames(entries: tuple[bytes, ...]) -> tuple[str, bytes, bytes]:
    """Build canonical start/commit evidence for one indivisible logical JSONL capture."""
    if not entries:
        raise ValueError("a capture frame must contain at least one metadata record")
    digest = _capture_digest(entries)
    capture_id = f"capture-{digest}"
    data = {"entry_count": len(entries), "entries_digest": digest}
    return (
        capture_id,
        _frame("capture_start", capture_id, data),
        _frame("capture_commit", capture_id, data),
    )


def _capture_digest(entries: tuple[bytes, ...]) -> str:
    return hashlib.sha256(b"".join(entry + b"\n" for entry in entries)).hexdigest()


def _frame(kind: str, identity: str, data: dict[str, object]) -> bytes:
    return _canonical_bytes(
        {
            "schema_version": _METADATA_SCHEMA_VERSION,
            "kind": kind,
            "id": identity,
            "data": data,
        }
    )


def _payload_kind(payload: object) -> str:
    record = _schema_object(
        payload,
        fields=frozenset({"schema_version", "kind", "id", "data"}),
        context="metadata log record",
    )
    if _integer(record, "schema_version") != _METADATA_SCHEMA_VERSION:
        raise ValueError("metadata log record has an unsupported schema version")
    kind = _text(record, "kind")
    _text(record, "id")
    _object(record, "data")
    if kind not in _ENTRY_KINDS | _FRAME_KINDS:
        raise ValueError("metadata log record has an unsupported kind")
    return kind


def _capture_start_from_payload(payload: object) -> tuple[str, int, str]:
    return _capture_frame_from_payload(payload, "capture_start")


def _capture_commit_from_payload(payload: object) -> tuple[str, int, str]:
    return _capture_frame_from_payload(payload, "capture_commit")


def _capture_frame_from_payload(payload: object, expected_kind: str) -> tuple[str, int, str]:
    if _payload_kind(payload) != expected_kind:
        raise ValueError("metadata log capture frame has an unexpected kind")
    record = _object(payload)
    data = _schema_object(
        _object(record, "data"),
        fields=frozenset({"entry_count", "entries_digest"}),
        context="metadata capture frame",
    )
    entry_count = _integer(data, "entry_count")
    if entry_count < 1:
        raise ValueError("metadata capture frame entry_count must be positive")
    digest = _text(data, "entries_digest")
    if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
        raise ValueError("metadata capture frame digest must be a SHA-256 hexadecimal digest")
    return _text(record, "id"), entry_count, digest


def _merge_raw_artifacts(
    known_artifacts: tuple[RawArtifact, ...], documents: tuple[PublicDocumentEnvelope, ...]
) -> dict[RawArtifactId, RawArtifact]:
    """Retain complete envelopes separately from provenance-only raw-reference closure facts."""
    artifacts = {artifact.artifact_id: artifact for artifact in known_artifacts}
    for document in documents:
        previous = artifacts.get(document.artifact.artifact_id)
        if previous is not None and previous != document.artifact:
            raise ValueError("a raw artifact identity is already recorded with different content")
        artifacts[document.artifact.artifact_id] = document.artifact
    return artifacts


def _batch_records(
    batch: PublicSignalBatch,
    estimate_observation_counts: dict[str, int],
) -> tuple[
    tuple[
        tuple[str, str],
        bytes,
        _StoredPublicSignalRecord,
    ],
    ...,
]:
    records: list[
        tuple[
            tuple[str, str],
            bytes,
            _StoredPublicSignalRecord,
        ]
    ] = []
    for document in batch.documents:
        records.append(
            _record("document", document.document_id.value, _envelope_payload(document), None)
        )
    for entry in batch.calendar_entries:
        records.append(
            _record("calendar_entry", entry.entry_id.value, _calendar_payload(entry), entry)
        )
    for estimate in batch.estimate_versions:
        data = _estimate_payload(estimate)
        revision_identity = _estimate_revision_identity(estimate)
        observation_number = estimate_observation_counts.get(revision_identity, 0) + 1
        estimate_observation_counts[revision_identity] = observation_number
        records.append(
            _record(
                "estimate",
                _estimate_record_identity(estimate, data, observation_number),
                data,
                estimate,
            )
        )
    for family in batch.release_families:
        for member in family.member_documents:
            association = ReleaseFamily(family.family_id, (member,), family.recorded_at)
            records.append(
                _record(
                    "release_family_membership",
                    _family_membership_identity(association),
                    _family_membership_payload(association),
                    association,
                )
            )
    for disclosure in batch.disclosures:
        records.append(
            _record(
                "disclosure",
                disclosure.disclosure_id.value,
                _disclosure_payload(disclosure),
                disclosure,
            )
        )
    return tuple(records)


def _associate_documents_with_persisted_release_families(
    batch: PublicSignalBatch,
    persisted_families: tuple[ReleaseFamily, ...],
    persisted_documents: tuple[PublicDocumentEnvelope, ...],
) -> PublicSignalBatch:
    """Associate repeated exact bytes without asserting independent corroboration.

    A singleton stays standalone until a second distinct document envelope has the same exact
    content.  At that point, append-only membership records associate every unassociated copy to
    one family in the same capture.  Caller-supplied or already-persisted family identities remain
    authoritative; only an otherwise ungrouped exact-content set receives a deterministic family
    identity derived from its SHA-256 digest.
    """
    known_families = validate_release_family_content_closure(
        batch.release_families, persisted_families
    )
    family_by_content = {family.content: family for family in known_families}
    documents_by_id = {document.document_id: document for document in persisted_documents}
    for document in batch.documents:
        documents_by_id[document.document_id] = document

    associations: list[ReleaseFamily] = []
    association_documents: dict[PublicDocumentId, PublicDocumentEnvelope] = {}
    documents_by_content: dict[ContentIdentity, list[PublicDocumentEnvelope]] = {}
    for document in documents_by_id.values():
        documents_by_content.setdefault(document.artifact.content, []).append(document)
    for content, documents in documents_by_content.items():
        if len(documents) < 2:
            continue
        family = family_by_content.get(content)
        family_id = (
            _deterministic_exact_content_release_family_id(content)
            if family is None
            else family.family_id
        )
        associated_ids = () if family is None else family.member_document_ids
        for document in sorted(documents, key=lambda item: item.document_id.value):
            if document.document_id in associated_ids:
                continue
            associations.append(
                ReleaseFamily(family_id, (document,), document.artifact.recorded_at)
            )
            association_documents[document.document_id] = document
    if not associations:
        return batch
    original_document_ids = {document.document_id for document in batch.documents}
    persisted_association_documents = tuple(
        document
        for _, document in sorted(association_documents.items(), key=lambda item: item[0].value)
        if document.document_id not in original_document_ids
    )
    return PublicSignalBatch(
        documents=(*batch.documents, *persisted_association_documents),
        calendar_entries=batch.calendar_entries,
        estimate_versions=batch.estimate_versions,
        release_families=(*batch.release_families, *associations),
        disclosures=batch.disclosures,
    )


def _deterministic_exact_content_release_family_id(content: ContentIdentity) -> ReleaseFamilyId:
    """Name an inferred exact-content family without making an external truth claim."""
    return ReleaseFamilyId(f"exact-content-sha256-{content.content_hash.digest}")


def _validate_exact_content_release_family_membership(
    documents: tuple[PublicDocumentEnvelope, ...],
    families: tuple[ReleaseFamily, ...],
) -> None:
    """Reject multiple exact-content documents that lack one complete family association."""
    families = validate_release_family_content_closure(families)
    family_by_content = {family.content: family for family in families}
    documents_by_content: dict[ContentIdentity, set[PublicDocumentId]] = {}
    for document in documents:
        documents_by_content.setdefault(document.artifact.content, set()).add(document.document_id)
    for content, document_ids in documents_by_content.items():
        if len(document_ids) < 2:
            continue
        family = family_by_content.get(content)
        if family is None or not document_ids.issubset(set(family.member_document_ids)):
            raise ValueError(
                "duplicate exact-content documents must belong to one exact-content release family"
            )


def _estimate_revision_identity(estimate: EstimateVersion) -> str:
    """Return the logical revision identity whose duplicate observations are conflicts."""
    return f"{estimate.lineage_id.value}:{estimate.revision.version_id.value}"


def _estimate_record_identity(
    estimate: EstimateVersion, data: dict[str, object], observation_number: int | None = None
) -> str:
    """Name one immutable observed estimate without collapsing equal revision observations."""
    digest = hashlib.sha256(_canonical_bytes(data)).hexdigest()
    identity = f"{_estimate_revision_identity(estimate)}:{digest}"
    if observation_number is None:
        return identity
    if observation_number < 1:
        raise ValueError("estimate observation number must be positive")
    return f"{identity}:observation-{observation_number}"


def _estimate_record_identity_matches(
    identity: str, estimate: EstimateVersion, data: dict[str, object]
) -> bool:
    """Accept legacy content identities and validate current per-observation identities."""
    legacy_identity = _estimate_record_identity(estimate, data)
    if identity == legacy_identity:
        return True
    prefix = f"{legacy_identity}:observation-"
    observation = identity.removeprefix(prefix)
    return (
        identity.startswith(prefix)
        and observation.isdecimal()
        and observation == str(int(observation))
        and int(observation) > 0
    )


def _validate_document_identities(
    existing: dict[PublicDocumentId, PublicDocumentEnvelope],
    documents: tuple[PublicDocumentEnvelope, ...],
) -> None:
    """Reject a document identifier that attempts to change its immutable envelope."""
    observed = dict(existing)
    for document in documents:
        previous = observed.get(document.document_id)
        if previous is not None and previous != document:
            raise ValueError("public document identity is already recorded with different content")
        observed[document.document_id] = document


def _commit_document_identities(
    target: dict[PublicDocumentId, PublicDocumentEnvelope],
    documents: tuple[PublicDocumentEnvelope, ...],
) -> None:
    for document in documents:
        target.setdefault(document.document_id, document)


def _record_values_from_payload(
    payload: object, raw_content_store: ContentAddressedByteStore | None
) -> tuple[
    tuple[PublicDocumentEnvelope, ...],
    _StoredPublicSignalRecord,
]:
    """Decode every persisted nested envelope so reopening cannot bypass its invariants."""
    record = _object(payload)
    kind, identity = _record_key(record)
    data = _object(record, "data")
    if kind == "document":
        document = _envelope_from_payload(data, raw_content_store)
        if identity != document.document_id.value:
            raise ValueError("document metadata identity must match its envelope")
        return (document,), None
    if kind == "calendar_entry":
        entry = _calendar_from_payload(data, raw_content_store)
        if identity != entry.entry_id.value:
            raise ValueError("calendar metadata identity must match its entry")
        return (entry.document,), entry
    if kind == "estimate":
        estimate = _estimate_from_payload(data, raw_content_store)
        if not _estimate_record_identity_matches(identity, estimate, _estimate_payload(estimate)):
            raise ValueError("estimate metadata identity must match its immutable version")
        return (estimate.document,), estimate
    if kind == "release_family_membership":
        family = _family_membership_from_payload(data, raw_content_store)
        if identity != _family_membership_identity(family):
            raise ValueError("release-family membership identity must match its association")
        return family.member_documents, family
    disclosure = _disclosure_from_payload(data, raw_content_store)
    if identity != disclosure.disclosure_id.value:
        raise ValueError("disclosure metadata identity must match its disclosure")
    return (disclosure.document,), disclosure


def _record(
    kind: str,
    identity: str,
    data: dict[str, object],
    record: _StoredPublicSignalRecord,
) -> tuple[
    tuple[str, str],
    bytes,
    _StoredPublicSignalRecord,
]:
    payload: dict[str, object] = {
        "schema_version": _METADATA_SCHEMA_VERSION,
        "kind": kind,
        "id": identity,
        "data": data,
    }
    return (kind, identity), _canonical_bytes(payload), record


def _record_key(payload: object) -> tuple[str, str]:
    kind = _payload_kind(payload)
    if kind not in _ENTRY_KINDS:
        raise ValueError("metadata log frame cannot be decoded as a metadata entry")
    object_payload = _object(payload)
    identity = _text(object_payload, "id")
    _object(object_payload, "data")
    return kind, identity


def _canonical_bytes(payload: object) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


def _timestamp_payload(value: UtcTimestamp) -> str:
    return value.value.isoformat()


def _timestamp(value: object) -> UtcTimestamp:
    return UtcTimestamp(datetime.fromisoformat(_string(value)))


def _content_payload(value: ContentIdentity) -> dict[str, object]:
    return {
        "algorithm": value.content_hash.algorithm.value,
        "digest": value.content_hash.digest,
        "byte_length": value.byte_length,
    }


def _content_from_payload(payload: object) -> ContentIdentity:
    value = _schema_object(
        payload,
        fields=frozenset({"algorithm", "digest", "byte_length"}),
        context="content identity",
    )
    return ContentIdentity(
        ContentHash(ContentHashAlgorithm(_text(value, "algorithm")), _text(value, "digest")),
        _integer(value, "byte_length"),
    )


def _source_payload(value: SourceReference) -> dict[str, str]:
    return {"source_id": value.source_id.value, "source_reference": value.source_reference}


def _source_from_payload(payload: object) -> SourceReference:
    value = _schema_object(
        payload,
        fields=frozenset({"source_id", "source_reference"}),
        context="source reference",
    )
    return SourceReference(SourceId(_text(value, "source_id")), _text(value, "source_reference"))


def _availability_payload(value: Availability) -> dict[str, str]:
    return {
        "source_available_at": _timestamp_payload(value.source_available_at),
        "source_availability_quality": value.source_availability_quality.value,
        "ingested_at": _timestamp_payload(value.ingested_at),
    }


def _availability_from_payload(payload: object) -> Availability:
    value = _schema_object(
        payload,
        fields=frozenset({"source_available_at", "source_availability_quality", "ingested_at"}),
        context="availability",
    )
    return Availability(
        _timestamp(value["source_available_at"]),
        TimestampQuality(_text(value, "source_availability_quality")),
        _timestamp(value["ingested_at"]),
    )


def _quality_payload(value: QualityAssessment) -> dict[str, object]:
    return {
        "status": value.status.value,
        "findings": [
            {"code": finding.code, "severity": finding.severity.value, "detail": finding.detail}
            for finding in value.findings
        ],
    }


def _quality_from_payload(payload: object) -> QualityAssessment:
    value = _schema_object(
        payload,
        fields=frozenset({"status", "findings"}),
        context="quality assessment",
    )
    findings_raw = _list(value, "findings")
    return QualityAssessment(
        QualityStatus(_text(value, "status")),
        tuple(
            QualityFinding(
                _text(
                    _schema_object(
                        item,
                        fields=frozenset({"code", "severity", "detail"}),
                        context="quality finding",
                    ),
                    "code",
                ),
                QualitySeverity(
                    _text(
                        _schema_object(
                            item,
                            fields=frozenset({"code", "severity", "detail"}),
                            context="quality finding",
                        ),
                        "severity",
                    )
                ),
                _text(
                    _schema_object(
                        item,
                        fields=frozenset({"code", "severity", "detail"}),
                        context="quality finding",
                    ),
                    "detail",
                ),
            )
            for item in findings_raw
        ),
    )


def _timestamp_fact_payload(value: TimestampFact) -> dict[str, object]:
    return {
        "role": value.role.value,
        "at": _timestamp_payload(value.at),
        "quality": value.quality.value,
        "original_text": value.original_text,
        "original_timezone": value.original_timezone,
    }


def _timestamp_fact_from_payload(payload: object) -> TimestampFact:
    value = _schema_object(
        payload,
        fields=frozenset({"role", "at", "quality", "original_text", "original_timezone"}),
        context="timestamp fact",
    )
    return TimestampFact(
        TimestampRole(_text(value, "role")),
        _timestamp(value["at"]),
        TimestampQuality(_text(value, "quality")),
        _optional_text(value, "original_text"),
        _optional_text(value, "original_timezone"),
    )


def _timeline_payload(value: DocumentTimeline) -> dict[str, object]:
    return {"facts": [_timestamp_fact_payload(fact) for fact in value.facts]}


def _timeline_from_payload(payload: object) -> DocumentTimeline:
    value = _schema_object(payload, fields=frozenset({"facts"}), context="document timeline")
    return DocumentTimeline(
        tuple(_timestamp_fact_from_payload(item) for item in _list(value, "facts"))
    )


def _artifact_payload(value: RawArtifact) -> dict[str, object]:
    return {
        "artifact_id": value.artifact_id.value,
        "provenance_id": value.provenance_id.value,
        "source": _source_payload(value.source),
        "content": _content_payload(value.content),
        "availability": _availability_payload(value.availability),
        "recorded_at": _timestamp_payload(value.recorded_at),
        "quality": _quality_payload(value.quality),
        "source_timestamps": [_timestamp_fact_payload(item) for item in value.source_timestamps],
        "content_type": value.content_type,
    }


def _artifact_from_payload(payload: object) -> RawArtifact:
    value = _schema_object(
        payload,
        fields=frozenset(
            {
                "artifact_id",
                "provenance_id",
                "source",
                "content",
                "availability",
                "recorded_at",
                "quality",
                "source_timestamps",
                "content_type",
            }
        ),
        context="raw artifact",
    )
    return RawArtifact(
        RawArtifactId(_text(value, "artifact_id")),
        ProvenanceId(_text(value, "provenance_id")),
        _source_from_payload(value["source"]),
        _content_from_payload(value["content"]),
        _availability_from_payload(value["availability"]),
        _timestamp(value["recorded_at"]),
        _quality_from_payload(value["quality"]),
        tuple(_timestamp_fact_from_payload(item) for item in _list(value, "source_timestamps")),
        _optional_text(value, "content_type"),
    )


def _acquisition_payload(value: AcquisitionMetadata) -> dict[str, object]:
    return {
        "requested_at": _timestamp_payload(value.requested_at),
        "requested_source": _source_payload(value.requested_source),
        "final_source": _source_payload(value.final_source),
        "status_code": value.status_code,
        "content_type": value.content_type,
        "content": _content_payload(value.content),
        "byte_length": value.byte_length,
        "redirects": [_source_payload(item) for item in value.redirects],
    }


def _acquisition_from_payload(payload: object) -> AcquisitionMetadata:
    value = _schema_object(
        payload,
        fields=frozenset(
            {
                "requested_at",
                "requested_source",
                "final_source",
                "status_code",
                "content_type",
                "content",
                "byte_length",
                "redirects",
            }
        ),
        context="acquisition metadata",
    )
    return AcquisitionMetadata(
        _timestamp(value["requested_at"]),
        _source_from_payload(value["requested_source"]),
        _source_from_payload(value["final_source"]),
        _integer(value, "status_code"),
        _text(value, "content_type"),
        _content_from_payload(value["content"]),
        _integer(value, "byte_length"),
        tuple(_source_from_payload(item) for item in _list(value, "redirects")),
    )


def _envelope_payload(value: PublicDocumentEnvelope) -> dict[str, object]:
    assert value.timeline is not None
    return {
        "document_id": value.document_id.value,
        "source_kind": value.source_kind.value,
        "artifact": _artifact_payload(value.artifact),
        "retention": value.retention.value,
        "retention_terms_version": value.retention_terms_version.value,
        "acquisition": _acquisition_payload(value.acquisition),
        "source_policy": value.source_policy.value,
        "timeline": _timeline_payload(value.timeline),
    }


def _envelope_from_payload(
    payload: object, raw_content_store: ContentAddressedByteStore | None = None
) -> PublicDocumentEnvelope:
    value = _schema_object(
        payload,
        fields=frozenset(
            {
                "document_id",
                "source_kind",
                "artifact",
                "retention",
                "retention_terms_version",
                "acquisition",
                "source_policy",
                "timeline",
            }
        ),
        context="public document envelope",
    )
    artifact = _artifact_from_payload(value["artifact"])
    retention = RawRetentionMode(_text(value, "retention"))
    if retention is RawRetentionMode.RETAIN_EXACT_BYTES:
        if raw_content_store is None:
            raise ValueError("retained-document metadata requires a content-addressed byte store")
        raw_bytes = raw_content_store.get(artifact.content)
    else:
        raw_bytes = None
    return PublicDocumentEnvelope(
        PublicDocumentId(_text(value, "document_id")),
        PublicSourceKind(_text(value, "source_kind")),
        artifact,
        retention,
        VersionRef(_text(value, "retention_terms_version")),
        _acquisition_from_payload(value["acquisition"]),
        PublicSourcePolicy(_text(value, "source_policy")),
        raw_bytes,
        _timeline_from_payload(value["timeline"]),
    )


def _knowledge_payload(value: KnowledgeTimeline) -> dict[str, object]:
    return {
        "availability": _availability_payload(value.availability),
        "parsed_at": _timestamp_payload(value.parsed_at),
        "recorded_at": _timestamp_payload(value.recorded_at),
    }


def _knowledge_from_payload(payload: object) -> KnowledgeTimeline:
    value = _schema_object(
        payload,
        fields=frozenset({"availability", "parsed_at", "recorded_at"}),
        context="knowledge timeline",
    )
    return KnowledgeTimeline(
        _availability_from_payload(value["availability"]),
        _timestamp(value["parsed_at"]),
        _timestamp(value["recorded_at"]),
    )


def _revision_payload(value: RevisionMetadata) -> dict[str, object]:
    return {
        "kind": value.kind.value,
        "version_id": value.version_id.value,
        "predecessor_version_id": (
            None if value.predecessor_version_id is None else value.predecessor_version_id.value
        ),
        "revision_available_at": _timestamp_payload(value.revision_available_at),
    }


def _revision_from_payload(payload: object) -> RevisionMetadata:
    value = _schema_object(
        payload,
        fields=frozenset({"kind", "version_id", "predecessor_version_id", "revision_available_at"}),
        context="revision metadata",
    )
    predecessor = _optional_text(value, "predecessor_version_id")
    return RevisionMetadata(
        RevisionKind(_text(value, "kind")),
        VersionRef(_text(value, "version_id")),
        None if predecessor is None else VersionRef(predecessor),
        _timestamp(value["revision_available_at"]),
    )


def _provenance_payload(value: NormalizedProvenance) -> dict[str, object]:
    return {
        "provenance_id": value.provenance_id.value,
        "raw_artifacts": [
            {
                "artifact_id": item.artifact_id.value,
                "content": _content_payload(item.content),
                "availability": _availability_payload(item.availability),
                "recorded_at": _timestamp_payload(item.recorded_at),
            }
            for item in value.raw_artifacts
        ],
        "schema_version": value.schema_version.value,
        "serialization_version": value.serialization_version.value,
        "normalizer_version": value.normalizer_version.value,
    }


def _provenance_from_payload(payload: object) -> NormalizedProvenance:
    value = _schema_object(
        payload,
        fields=frozenset(
            {
                "provenance_id",
                "raw_artifacts",
                "schema_version",
                "serialization_version",
                "normalizer_version",
            }
        ),
        context="normalized provenance",
    )
    artifacts = tuple(
        RawArtifactReference(
            RawArtifactId(
                _text(
                    _schema_object(
                        item,
                        fields=frozenset({"artifact_id", "content", "availability", "recorded_at"}),
                        context="raw artifact reference",
                    ),
                    "artifact_id",
                )
            ),
            _content_from_payload(
                _schema_object(
                    item,
                    fields=frozenset({"artifact_id", "content", "availability", "recorded_at"}),
                    context="raw artifact reference",
                )["content"]
            ),
            _availability_from_payload(
                _schema_object(
                    item,
                    fields=frozenset({"artifact_id", "content", "availability", "recorded_at"}),
                    context="raw artifact reference",
                )["availability"]
            ),
            _timestamp(
                _schema_object(
                    item,
                    fields=frozenset({"artifact_id", "content", "availability", "recorded_at"}),
                    context="raw artifact reference",
                )["recorded_at"]
            ),
        )
        for item in _list(value, "raw_artifacts")
    )
    return NormalizedProvenance(
        ProvenanceId(_text(value, "provenance_id")),
        artifacts,
        VersionRef(_text(value, "schema_version")),
        VersionRef(_text(value, "serialization_version")),
        VersionRef(_text(value, "normalizer_version")),
    )


def _calendar_payload(value: EarningsCalendarEntry) -> dict[str, object]:
    return {
        "entry_id": value.entry_id.value,
        "lineage_id": value.lineage_id.value,
        "issuer_id": value.issuer_id.value,
        "scheduled_for": _timestamp_fact_payload(value.scheduled_for),
        "release_timing": value.release_timing.value,
        "document": _envelope_payload(value.document),
        "knowledge": _knowledge_payload(value.knowledge),
        "revision": _revision_payload(value.revision),
        "quality": _quality_payload(value.quality),
    }


def _calendar_from_payload(
    payload: object, raw_content_store: ContentAddressedByteStore | None = None
) -> EarningsCalendarEntry:
    value = _schema_object(
        payload,
        fields=frozenset(
            {
                "entry_id",
                "lineage_id",
                "issuer_id",
                "scheduled_for",
                "release_timing",
                "document",
                "knowledge",
                "revision",
                "quality",
            }
        ),
        context="calendar entry",
    )
    return EarningsCalendarEntry(
        EarningsCalendarEntryId(_text(value, "entry_id")),
        EarningsCalendarLineageId(_text(value, "lineage_id")),
        IssuerId(_text(value, "issuer_id")),
        _timestamp_fact_from_payload(value["scheduled_for"]),
        EarningsReleaseTiming(_text(value, "release_timing")),
        _envelope_from_payload(value["document"], raw_content_store),
        _knowledge_from_payload(value["knowledge"]),
        _revision_from_payload(value["revision"]),
        _quality_from_payload(value["quality"]),
    )


def _estimate_payload(value: EstimateVersion) -> dict[str, object]:
    return {
        "lineage_id": value.lineage_id.value,
        "estimate_id": value.estimate_id,
        "metric": value.metric,
        "fiscal_period": value.fiscal_period,
        "value": None if value.value is None else str(value.value),
        "document": _envelope_payload(value.document),
        "provenance": _provenance_payload(value.provenance),
        "knowledge": _knowledge_payload(value.knowledge),
        "revision": _revision_payload(value.revision),
        "quality": _quality_payload(value.quality),
    }


def _estimate_from_payload(
    payload: object, raw_content_store: ContentAddressedByteStore | None = None
) -> EstimateVersion:
    value = _schema_object(
        payload,
        fields=frozenset(
            {
                "lineage_id",
                "estimate_id",
                "metric",
                "fiscal_period",
                "value",
                "document",
                "provenance",
                "knowledge",
                "revision",
                "quality",
            }
        ),
        context="estimate version",
    )
    decimal_value = _optional_text(value, "value")
    return EstimateVersion(
        EstimateLineageId(_text(value, "lineage_id")),
        _text(value, "estimate_id"),
        _text(value, "metric"),
        _text(value, "fiscal_period"),
        None if decimal_value is None else Decimal(decimal_value),
        _envelope_from_payload(value["document"], raw_content_store),
        _provenance_from_payload(value["provenance"]),
        _knowledge_from_payload(value["knowledge"]),
        _revision_from_payload(value["revision"]),
        _quality_from_payload(value["quality"]),
    )


def _family_membership_identity(value: ReleaseFamily) -> str:
    if len(value.member_documents) != 1:
        raise ValueError("a persisted release-family membership must contain exactly one document")
    return f"{value.family_id.value}:{value.member_document_ids[0].value}"


def _family_membership_payload(value: ReleaseFamily) -> dict[str, object]:
    if len(value.member_documents) != 1:
        raise ValueError("a persisted release-family membership must contain exactly one document")
    return {
        "family_id": value.family_id.value,
        "content": _content_payload(value.content),
        "member_document": _envelope_payload(value.member_documents[0]),
        "recorded_at": _timestamp_payload(value.recorded_at),
    }


def _family_membership_from_payload(
    payload: object, raw_content_store: ContentAddressedByteStore | None = None
) -> ReleaseFamily:
    value = _schema_object(
        payload,
        fields=frozenset({"family_id", "content", "member_document", "recorded_at"}),
        context="release-family membership",
    )
    family = ReleaseFamily(
        ReleaseFamilyId(_text(value, "family_id")),
        (_envelope_from_payload(value["member_document"], raw_content_store),),
        _timestamp(value["recorded_at"]),
    )
    if _content_from_payload(value["content"]) != family.content:
        raise ValueError("release-family content must match every member document")
    return family


def _disclosure_payload(value: DisclosureDocument) -> dict[str, object]:
    return {
        "disclosure_id": value.disclosure_id.value,
        "lineage_id": value.lineage_id.value,
        "kind": value.kind.value,
        "document": _envelope_payload(value.document),
        "first_seen_at": _timestamp_fact_payload(value.first_seen_at),
        "transaction_at": (
            None if value.transaction_at is None else _timestamp_fact_payload(value.transaction_at)
        ),
        "disclosed_at": (
            None if value.disclosed_at is None else _timestamp_fact_payload(value.disclosed_at)
        ),
        "filing_accepted_at": (
            None
            if value.filing_accepted_at is None
            else _timestamp_fact_payload(value.filing_accepted_at)
        ),
        "knowledge": _knowledge_payload(value.knowledge),
        "revision": _revision_payload(value.revision),
        "quality": _quality_payload(value.quality),
    }


def _disclosure_from_payload(
    payload: object, raw_content_store: ContentAddressedByteStore | None = None
) -> DisclosureDocument:
    value = _schema_object(
        payload,
        fields=frozenset(
            {
                "disclosure_id",
                "lineage_id",
                "kind",
                "document",
                "first_seen_at",
                "transaction_at",
                "disclosed_at",
                "filing_accepted_at",
                "knowledge",
                "revision",
                "quality",
            }
        ),
        context="disclosure document",
    )
    return DisclosureDocument(
        DisclosureDocumentId(_text(value, "disclosure_id")),
        DisclosureLineageId(_text(value, "lineage_id")),
        DisclosureKind(_text(value, "kind")),
        _envelope_from_payload(value["document"], raw_content_store),
        _timestamp_fact_from_payload(value["first_seen_at"]),
        _optional_timestamp_fact(value, "transaction_at"),
        _optional_timestamp_fact(value, "disclosed_at"),
        _optional_timestamp_fact(value, "filing_accepted_at"),
        _knowledge_from_payload(value["knowledge"]),
        _revision_from_payload(value["revision"]),
        _quality_from_payload(value["quality"]),
    )


def _optional_timestamp_fact(value: dict[str, Any], field: str) -> TimestampFact | None:
    candidate = value.get(field)
    return None if candidate is None else _timestamp_fact_from_payload(candidate)


def _object(value: object, field: str | None = None) -> dict[str, Any]:
    candidate = value if field is None else _object(value)[field]
    if not isinstance(candidate, dict):
        raise ValueError("metadata value must be an object")
    return candidate


def _schema_object(value: object, *, fields: frozenset[str], context: str) -> dict[str, Any]:
    """Reject missing or unknown JSON object members at the versioned metadata boundary."""
    object_value = _object(value)
    present = set(object_value)
    missing = fields - present
    unknown = present - fields
    if missing:
        raise ValueError(f"{context} is missing required fields: {', '.join(sorted(missing))}")
    if unknown:
        raise ValueError(f"{context} contains unknown fields: {', '.join(sorted(unknown))}")
    return object_value


def _list(value: dict[str, Any], field: str) -> list[object]:
    candidate = value.get(field)
    if not isinstance(candidate, list):
        raise ValueError(f"metadata field {field} must be a list")
    return candidate


def _string(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("metadata value must be a string")
    return value


def _text(value: dict[str, Any], field: str) -> str:
    candidate = value.get(field)
    if not isinstance(candidate, str) or not candidate or candidate != candidate.strip():
        raise ValueError(f"metadata field {field} must be non-empty text")
    return candidate


def _optional_text(value: dict[str, Any], field: str) -> str | None:
    candidate = value.get(field)
    if candidate is None:
        return None
    if not isinstance(candidate, str):
        raise ValueError(f"metadata field {field} must be text or null")
    return candidate


def _integer(value: dict[str, Any], field: str) -> int:
    candidate = value.get(field)
    if not isinstance(candidate, int) or isinstance(candidate, bool):
        raise ValueError(f"metadata field {field} must be an integer")
    return candidate
