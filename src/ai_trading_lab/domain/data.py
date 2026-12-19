"""Generic immutable raw-data, provenance, revision, and point-in-time contracts."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256

from ai_trading_lab.domain.identifiers import (
    ConflictId,
    InstrumentId,
    NormalizedObservationId,
    ObservationLineageId,
    ProvenanceId,
    RawArtifactId,
    SourceId,
    VersionRef,
)
from ai_trading_lab.domain.provenance import validate_inert_source_reference
from ai_trading_lab.domain.temporal import (
    EffectiveTimeRange,
    TimestampQuality,
    TimestampRole,
    UtcTimestamp,
)

_SHA256_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def _require_text(value: str, *, field: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if not value or value != value.strip():
        raise ValueError(f"{field} must be non-empty and contain no surrounding whitespace")


def _require_tuple(value: object, *, field: str) -> tuple[object, ...]:
    if not isinstance(value, tuple):
        raise TypeError(f"{field} must be a tuple")
    return value


class ContentHashAlgorithm(StrEnum):
    """Content-addressing algorithms admitted by the generic foundation."""

    SHA256 = "sha256"


@dataclass(frozen=True, slots=True)
class ContentHash:
    """A validated SHA-256 identity for immutable bytes."""

    algorithm: ContentHashAlgorithm
    digest: str

    def __post_init__(self) -> None:
        if not isinstance(self.algorithm, ContentHashAlgorithm):
            raise TypeError("algorithm must be a ContentHashAlgorithm")
        if self.algorithm is not ContentHashAlgorithm.SHA256:
            raise ValueError("only sha256 content hashes are supported")
        if not isinstance(self.digest, str):
            raise TypeError("digest must be a string")
        if _SHA256_DIGEST.fullmatch(self.digest) is None:
            raise ValueError("digest must be a lowercase 64-character SHA-256 hexadecimal digest")

    @classmethod
    def from_bytes(cls, content: bytes) -> ContentHash:
        """Return the SHA-256 identity of immutable raw *content*."""
        if not isinstance(content, bytes):
            raise TypeError("content must be bytes")
        return cls(ContentHashAlgorithm.SHA256, sha256(content).hexdigest())

    def __str__(self) -> str:
        return f"{self.algorithm}:{self.digest}"


@dataclass(frozen=True, slots=True)
class ContentIdentity:
    """Byte-level identity used for exact deduplication and verified content-store reads."""

    content_hash: ContentHash
    byte_length: int

    def __post_init__(self) -> None:
        if not isinstance(self.content_hash, ContentHash):
            raise TypeError("content_hash must be a ContentHash")
        if not isinstance(self.byte_length, int) or isinstance(self.byte_length, bool):
            raise TypeError("byte_length must be an integer")
        if self.byte_length < 0:
            raise ValueError("byte_length must not be negative")

    @classmethod
    def from_bytes(cls, content: bytes) -> ContentIdentity:
        """Return the identity of immutable raw *content*."""
        if not isinstance(content, bytes):
            raise TypeError("content must be bytes")
        return cls(content_hash=ContentHash.from_bytes(content), byte_length=len(content))


@dataclass(frozen=True, slots=True)
class SourceReference:
    """Inert provider/source identity plus a safe stable item reference; never credentials."""

    source_id: SourceId
    source_reference: str

    def __post_init__(self) -> None:
        if not isinstance(self.source_id, SourceId):
            raise TypeError("source_id must be a SourceId")
        validate_inert_source_reference(self.source_reference)


@dataclass(frozen=True, slots=True)
class TimestampFact:
    """A source timestamp retained with its original precision and confidence."""

    role: TimestampRole
    at: UtcTimestamp
    quality: TimestampQuality
    original_text: str | None = None
    original_timezone: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.role, TimestampRole):
            raise TypeError("role must be a TimestampRole")
        if not isinstance(self.at, UtcTimestamp):
            raise TypeError("at must be a UtcTimestamp")
        if not isinstance(self.quality, TimestampQuality):
            raise TypeError("quality must be a TimestampQuality")
        if self.quality is TimestampQuality.UNKNOWN:
            raise ValueError("an unknown timestamp must be omitted instead of assigned a value")
        if self.original_text is not None:
            _require_text(self.original_text, field="original_text")
        if self.original_timezone is not None:
            _require_text(self.original_timezone, field="original_timezone")


_FORBIDDEN_RAW_TIMESTAMP_ROLES = frozenset(
    {
        TimestampRole.AVAILABLE_AT,
        TimestampRole.INGESTED_AT,
        TimestampRole.PARSED_AT,
        TimestampRole.ALERTED_AT,
        TimestampRole.RECORDED_AT,
        TimestampRole.DECISION_AT,
    }
)


def validate_raw_source_timestamps(
    source_timestamps: tuple[TimestampFact, ...],
) -> tuple[TimestampFact, ...]:
    """Validate timestamp facts admitted at the raw-capture ownership boundary.

    Availability and local pipeline roles are owned by dedicated raw metadata or later normalized
    records. A raw source may therefore retain only source/provider/effective/revision facts.
    """
    if not isinstance(source_timestamps, tuple):
        raise TypeError("source_timestamps must be a tuple")
    if not all(isinstance(timestamp, TimestampFact) for timestamp in source_timestamps):
        raise TypeError("source_timestamps must contain only TimestampFact values")
    roles = tuple(timestamp.role for timestamp in source_timestamps)
    if len(roles) != len(set(roles)):
        raise ValueError("source_timestamps must not repeat a role")
    if _FORBIDDEN_RAW_TIMESTAMP_ROLES & set(roles):
        raise ValueError("source_timestamps must not contain availability or local pipeline roles")
    return source_timestamps


@dataclass(frozen=True, slots=True)
class Availability:
    """Independently tracked source availability and durable local ingestion times."""

    source_available_at: UtcTimestamp
    source_availability_quality: TimestampQuality
    ingested_at: UtcTimestamp

    def __post_init__(self) -> None:
        if not isinstance(self.source_available_at, UtcTimestamp):
            raise TypeError("source_available_at must be a UtcTimestamp")
        if not isinstance(self.source_availability_quality, TimestampQuality):
            raise TypeError("source_availability_quality must be a TimestampQuality")
        if self.source_availability_quality is TimestampQuality.UNKNOWN:
            raise ValueError(
                "unknown source availability must use ingested_at with inferred timestamp quality"
            )
        if not isinstance(self.ingested_at, UtcTimestamp):
            raise TypeError("ingested_at must be a UtcTimestamp")
        if self.source_available_at > self.ingested_at:
            raise ValueError("source_available_at must not be after ingested_at")
        if (
            self.source_availability_quality is TimestampQuality.INFERRED
            and self.source_available_at != self.ingested_at
        ):
            raise ValueError("inferred source availability must equal the local ingestion time")


class RevisionKind(StrEnum):
    """Explicit immutable-version lifecycle kinds."""

    ORIGINAL = "original"
    CORRECTION = "correction"
    RESTATEMENT = "restatement"
    RETRACTION = "retraction"


@dataclass(frozen=True, slots=True)
class RevisionMetadata:
    """Immutable revision identity and its knowledge availability."""

    kind: RevisionKind
    version_id: VersionRef
    predecessor_version_id: VersionRef | None
    revision_available_at: UtcTimestamp

    def __post_init__(self) -> None:
        if not isinstance(self.kind, RevisionKind):
            raise TypeError("kind must be a RevisionKind")
        if not isinstance(self.version_id, VersionRef):
            raise TypeError("version_id must be a VersionRef")
        if self.predecessor_version_id is not None and not isinstance(
            self.predecessor_version_id, VersionRef
        ):
            raise TypeError("predecessor_version_id must be a VersionRef or None")
        if not isinstance(self.revision_available_at, UtcTimestamp):
            raise TypeError("revision_available_at must be a UtcTimestamp")
        if self.kind is RevisionKind.ORIGINAL and self.predecessor_version_id is not None:
            raise ValueError("an original revision must not name a predecessor")
        if self.kind is not RevisionKind.ORIGINAL and self.predecessor_version_id is None:
            raise ValueError("a non-original revision must name a predecessor")
        if self.predecessor_version_id == self.version_id:
            raise ValueError("a revision must not name itself as its predecessor")


@dataclass(frozen=True, slots=True)
class KnowledgeTimeline:
    """Knowledge-time facts kept separate from economic-effective time."""

    availability: Availability
    parsed_at: UtcTimestamp
    recorded_at: UtcTimestamp

    def __post_init__(self) -> None:
        if not isinstance(self.availability, Availability):
            raise TypeError("availability must be an Availability")
        if not isinstance(self.parsed_at, UtcTimestamp):
            raise TypeError("parsed_at must be a UtcTimestamp")
        if not isinstance(self.recorded_at, UtcTimestamp):
            raise TypeError("recorded_at must be a UtcTimestamp")
        if self.parsed_at < self.availability.ingested_at:
            raise ValueError("parsed_at must not be before ingested_at")
        if self.recorded_at < self.parsed_at:
            raise ValueError("recorded_at must not be before parsed_at")


@dataclass(frozen=True, slots=True)
class KnowledgeCutoffs:
    """Independent historical knowledge cutoffs; no field is derived from another."""

    source_availability_cutoff: UtcTimestamp
    local_ingestion_cutoff: UtcTimestamp
    revision_availability_cutoff: UtcTimestamp
    normalized_parsing_cutoff: UtcTimestamp
    recording_cutoff: UtcTimestamp

    def __post_init__(self) -> None:
        values = (
            self.source_availability_cutoff,
            self.local_ingestion_cutoff,
            self.revision_availability_cutoff,
            self.normalized_parsing_cutoff,
            self.recording_cutoff,
        )
        if not all(isinstance(value, UtcTimestamp) for value in values):
            raise TypeError("all knowledge cutoffs must be UtcTimestamp values")

    def includes(self, timeline: KnowledgeTimeline, revision: RevisionMetadata) -> bool:
        """Return whether every knowledge fact was available under its independent cutoff."""
        if not isinstance(timeline, KnowledgeTimeline):
            raise TypeError("timeline must be a KnowledgeTimeline")
        if not isinstance(revision, RevisionMetadata):
            raise TypeError("revision must be a RevisionMetadata")
        return (
            timeline.availability.source_available_at <= self.source_availability_cutoff
            and timeline.availability.ingested_at <= self.local_ingestion_cutoff
            and revision.revision_available_at <= self.revision_availability_cutoff
            and timeline.parsed_at <= self.normalized_parsing_cutoff
            and timeline.recorded_at <= self.recording_cutoff
        )


@dataclass(frozen=True, slots=True)
class PointInTimeQuery:
    """A historical query with explicitly separate knowledge and economic-effective filters."""

    knowledge_cutoffs: KnowledgeCutoffs
    effective_at: UtcTimestamp

    def __post_init__(self) -> None:
        if not isinstance(self.knowledge_cutoffs, KnowledgeCutoffs):
            raise TypeError("knowledge_cutoffs must be a KnowledgeCutoffs")
        if not isinstance(self.effective_at, UtcTimestamp):
            raise TypeError("effective_at must be a UtcTimestamp")


class QualitySeverity(StrEnum):
    """Severity of a persisted data-quality finding."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class QualityStatus(StrEnum):
    """Data-quality state that remains explicit rather than silently resolving uncertainty."""

    ACCEPTED = "accepted"
    UNCERTAIN = "uncertain"
    QUARANTINED = "quarantined"


@dataclass(frozen=True, slots=True)
class QualityFinding:
    """A stable machine-readable finding attached to a source artifact or observation."""

    code: str
    severity: QualitySeverity
    detail: str

    def __post_init__(self) -> None:
        _require_text(self.code, field="code")
        if not isinstance(self.severity, QualitySeverity):
            raise TypeError("severity must be a QualitySeverity")
        _require_text(self.detail, field="detail")


@dataclass(frozen=True, slots=True)
class QualityAssessment:
    """Explicit quality state and non-duplicated findings for preserved data."""

    status: QualityStatus
    findings: tuple[QualityFinding, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.status, QualityStatus):
            raise TypeError("status must be a QualityStatus")
        findings = _require_tuple(self.findings, field="findings")
        if not all(isinstance(finding, QualityFinding) for finding in findings):
            raise TypeError("findings must contain only QualityFinding values")
        codes = tuple(finding.code for finding in findings if isinstance(finding, QualityFinding))
        if len(codes) != len(set(codes)):
            raise ValueError("findings must not repeat a code")
        severities = {
            finding.severity for finding in findings if isinstance(finding, QualityFinding)
        }
        if self.status is QualityStatus.ACCEPTED and QualitySeverity.ERROR in severities:
            raise ValueError("accepted data cannot contain an error finding")
        if self.status is QualityStatus.UNCERTAIN and not (
            {QualitySeverity.WARNING, QualitySeverity.ERROR} & severities
        ):
            raise ValueError("uncertain data requires a warning or error finding")
        if self.status is QualityStatus.QUARANTINED and QualitySeverity.ERROR not in severities:
            raise ValueError("quarantined data requires an error finding")


@dataclass(frozen=True, slots=True)
class RawArtifactReference:
    """Exact immutable raw-artifact lineage for a normalized version."""

    artifact_id: RawArtifactId
    content: ContentIdentity
    availability: Availability
    recorded_at: UtcTimestamp

    def __post_init__(self) -> None:
        if not isinstance(self.artifact_id, RawArtifactId):
            raise TypeError("artifact_id must be a RawArtifactId")
        if not isinstance(self.content, ContentIdentity):
            raise TypeError("content must be a ContentIdentity")
        if not isinstance(self.availability, Availability):
            raise TypeError("availability must be an Availability")
        if not isinstance(self.recorded_at, UtcTimestamp):
            raise TypeError("recorded_at must be a UtcTimestamp")
        if self.recorded_at < self.availability.ingested_at:
            raise ValueError("recorded_at must not be before ingested_at")

    @classmethod
    def from_artifact(cls, artifact: RawArtifact) -> RawArtifactReference:
        """Capture exact immutable identity and knowledge evidence from *artifact*."""
        if not isinstance(artifact, RawArtifact):
            raise TypeError("artifact must be a RawArtifact")
        return cls(
            artifact.artifact_id,
            artifact.content,
            artifact.availability,
            artifact.recorded_at,
        )


@dataclass(frozen=True, slots=True)
class NormalizedProvenance:
    """Schema, serialization, parse-and-normalize implementation, and exact raw lineage.

    In the generic Milestone 2 contract, ``normalizer_version`` identifies the complete
    deterministic parse-and-normalize implementation. Source-specific work may split parser and
    normalizer identities only when a real boundary requires their independent versioning.
    """

    provenance_id: ProvenanceId
    raw_artifacts: tuple[RawArtifactReference, ...]
    schema_version: VersionRef
    serialization_version: VersionRef
    normalizer_version: VersionRef

    def __post_init__(self) -> None:
        if not isinstance(self.provenance_id, ProvenanceId):
            raise TypeError("provenance_id must be a ProvenanceId")
        artifacts = _require_tuple(self.raw_artifacts, field="raw_artifacts")
        if not artifacts:
            raise ValueError("raw_artifacts must contain at least one RawArtifactReference")
        if not all(isinstance(artifact, RawArtifactReference) for artifact in artifacts):
            raise TypeError("raw_artifacts must contain only RawArtifactReference values")
        artifact_ids = tuple(
            artifact.artifact_id
            for artifact in artifacts
            if isinstance(artifact, RawArtifactReference)
        )
        if len(artifact_ids) != len(set(artifact_ids)):
            raise ValueError("raw_artifacts must not repeat an artifact_id")
        object.__setattr__(
            self,
            "raw_artifacts",
            tuple(sorted(artifacts, key=lambda artifact: artifact.artifact_id.value)),
        )
        for value, field in (
            (self.schema_version, "schema_version"),
            (self.serialization_version, "serialization_version"),
            (self.normalizer_version, "normalizer_version"),
        ):
            if not isinstance(value, VersionRef):
                raise TypeError(f"{field} must be a VersionRef")

    def validate_knowledge_timeline(self, knowledge: KnowledgeTimeline) -> None:
        """Require derived knowledge to be no earlier than every contributing raw artifact."""
        if not isinstance(knowledge, KnowledgeTimeline):
            raise TypeError("knowledge must be a KnowledgeTimeline")
        for artifact in self.raw_artifacts:
            if (
                knowledge.availability.source_available_at
                < artifact.availability.source_available_at
            ):
                raise ValueError(
                    "source_available_at must not be before a contributing raw artifact"
                )
            if knowledge.availability.ingested_at < artifact.availability.ingested_at:
                raise ValueError("ingested_at must not be before a contributing raw artifact")
            if knowledge.recorded_at < artifact.recorded_at:
                raise ValueError("recorded_at must not be before a contributing raw artifact")


@dataclass(frozen=True, slots=True)
class RawArtifact:
    """Metadata for immutable raw bytes, persisted separately from the byte store."""

    artifact_id: RawArtifactId
    provenance_id: ProvenanceId
    source: SourceReference
    content: ContentIdentity
    availability: Availability
    recorded_at: UtcTimestamp
    quality: QualityAssessment
    source_timestamps: tuple[TimestampFact, ...] = ()
    content_type: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.artifact_id, RawArtifactId):
            raise TypeError("artifact_id must be a RawArtifactId")
        if not isinstance(self.provenance_id, ProvenanceId):
            raise TypeError("provenance_id must be a ProvenanceId")
        if not isinstance(self.source, SourceReference):
            raise TypeError("source must be a SourceReference")
        if not isinstance(self.content, ContentIdentity):
            raise TypeError("content must be a ContentIdentity")
        if not isinstance(self.availability, Availability):
            raise TypeError("availability must be an Availability")
        if not isinstance(self.recorded_at, UtcTimestamp):
            raise TypeError("recorded_at must be a UtcTimestamp")
        if self.recorded_at < self.availability.ingested_at:
            raise ValueError("recorded_at must not be before ingested_at")
        if not isinstance(self.quality, QualityAssessment):
            raise TypeError("quality must be a QualityAssessment")
        validate_raw_source_timestamps(self.source_timestamps)
        if self.content_type is not None:
            _require_text(self.content_type, field="content_type")


@dataclass(frozen=True, slots=True)
class NormalizedObservation:
    """One immutable normalized version with distinct economic and knowledge timelines."""

    observation_id: NormalizedObservationId
    lineage_id: ObservationLineageId
    observation_type: str
    provenance: NormalizedProvenance
    knowledge: KnowledgeTimeline
    effective_time: EffectiveTimeRange
    revision: RevisionMetadata
    quality: QualityAssessment

    def __post_init__(self) -> None:
        if not isinstance(self.observation_id, NormalizedObservationId):
            raise TypeError("observation_id must be a NormalizedObservationId")
        if not isinstance(self.lineage_id, ObservationLineageId):
            raise TypeError("lineage_id must be an ObservationLineageId")
        _require_text(self.observation_type, field="observation_type")
        if not isinstance(self.provenance, NormalizedProvenance):
            raise TypeError("provenance must be a NormalizedProvenance")
        if not isinstance(self.knowledge, KnowledgeTimeline):
            raise TypeError("knowledge must be a KnowledgeTimeline")
        self.provenance.validate_knowledge_timeline(self.knowledge)
        if not isinstance(self.effective_time, EffectiveTimeRange):
            raise TypeError("effective_time must be an EffectiveTimeRange")
        if not isinstance(self.revision, RevisionMetadata):
            raise TypeError("revision must be a RevisionMetadata")
        if self.revision.revision_available_at < self.knowledge.availability.source_available_at:
            raise ValueError("revision_available_at must not be before source_available_at")
        if self.revision.revision_available_at > self.knowledge.recorded_at:
            raise ValueError("revision_available_at must not be after recorded_at")
        if not isinstance(self.quality, QualityAssessment):
            raise TypeError("quality must be a QualityAssessment")

    def is_knowledge_eligible(self, query: PointInTimeQuery) -> bool:
        """Return whether this version was knowable under every independent cutoff."""
        if not isinstance(query, PointInTimeQuery):
            raise TypeError("query must be a PointInTimeQuery")
        return query.knowledge_cutoffs.includes(self.knowledge, self.revision)

    def is_effective_at(self, instant: UtcTimestamp) -> bool:
        """Return whether this version applies at the supplied economic-effective instant."""
        return self.effective_time.contains(instant)

    def is_eligible(self, query: PointInTimeQuery) -> bool:
        """Allow standalone eligibility only for originals.

        Corrections, restatements, and retractions require collection-level topology validation
        through :func:`select_revision_at` and can never authorize themselves in isolation.
        """
        return (
            self.revision.kind is RevisionKind.ORIGINAL
            and self.is_knowledge_eligible(query)
            and self.is_effective_at(query.effective_at)
        )


def normalized_observation_canonical_key(observation: NormalizedObservation) -> str:
    """Return a total canonical ordering key containing every immutable evidence field."""
    if not isinstance(observation, NormalizedObservation):
        raise TypeError("observation must be a NormalizedObservation")
    provenance = observation.provenance
    payload = {
        "effective_time": {
            "from": observation.effective_time.effective_from.value.isoformat(),
            "until": (
                observation.effective_time.effective_until.value.isoformat()
                if observation.effective_time.effective_until is not None
                else None
            ),
        },
        "knowledge": {
            "ingested_at": observation.knowledge.availability.ingested_at.value.isoformat(),
            "parsed_at": observation.knowledge.parsed_at.value.isoformat(),
            "recorded_at": observation.knowledge.recorded_at.value.isoformat(),
            "source_available_at": (
                observation.knowledge.availability.source_available_at.value.isoformat()
            ),
            "source_availability_quality": (
                observation.knowledge.availability.source_availability_quality.value
            ),
        },
        "lineage_id": observation.lineage_id.value,
        "observation_id": observation.observation_id.value,
        "observation_type": observation.observation_type,
        "provenance": {
            "normalizer_version": provenance.normalizer_version.value,
            "provenance_id": provenance.provenance_id.value,
            "raw_artifacts": [
                {
                    "algorithm": artifact.content.content_hash.algorithm.value,
                    "artifact_id": artifact.artifact_id.value,
                    "byte_length": artifact.content.byte_length,
                    "digest": artifact.content.content_hash.digest,
                    "ingested_at": artifact.availability.ingested_at.value.isoformat(),
                    "recorded_at": artifact.recorded_at.value.isoformat(),
                    "source_available_at": (
                        artifact.availability.source_available_at.value.isoformat()
                    ),
                    "source_availability_quality": (
                        artifact.availability.source_availability_quality.value
                    ),
                }
                for artifact in provenance.raw_artifacts
            ],
            "schema_version": provenance.schema_version.value,
            "serialization_version": provenance.serialization_version.value,
        },
        "quality": {
            "findings": [
                {
                    "code": finding.code,
                    "detail": finding.detail,
                    "severity": finding.severity.value,
                }
                for finding in observation.quality.findings
            ],
            "status": observation.quality.status.value,
        },
        "revision": {
            "available_at": observation.revision.revision_available_at.value.isoformat(),
            "kind": observation.revision.kind.value,
            "predecessor": (
                observation.revision.predecessor_version_id.value
                if observation.revision.predecessor_version_id is not None
                else None
            ),
            "version_id": observation.revision.version_id.value,
        },
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


@dataclass(frozen=True, slots=True)
class ExactContentDuplicate:
    """An explicit exact-byte duplicate link; release-family matching remains future work."""

    canonical_artifact_id: RawArtifactId
    duplicate_artifact_id: RawArtifactId
    content_hash: ContentHash

    def __post_init__(self) -> None:
        if not isinstance(self.canonical_artifact_id, RawArtifactId):
            raise TypeError("canonical_artifact_id must be a RawArtifactId")
        if not isinstance(self.duplicate_artifact_id, RawArtifactId):
            raise TypeError("duplicate_artifact_id must be a RawArtifactId")
        if self.canonical_artifact_id == self.duplicate_artifact_id:
            raise ValueError("a duplicate artifact must differ from its canonical artifact")
        if not isinstance(self.content_hash, ContentHash):
            raise TypeError("content_hash must be a ContentHash")


class ConflictStatus(StrEnum):
    """Resolution state for conflicting observations that must remain preserved."""

    UNRESOLVED = "unresolved"
    RESOLVED = "resolved"


@dataclass(frozen=True, slots=True)
class ObservationConflictEvidence:
    """Exact immutable observation version referenced by conflict evidence."""

    observation_id: NormalizedObservationId
    lineage_id: ObservationLineageId
    version_id: VersionRef
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata

    def __post_init__(self) -> None:
        if not isinstance(self.observation_id, NormalizedObservationId):
            raise TypeError("observation_id must be a NormalizedObservationId")
        if not isinstance(self.lineage_id, ObservationLineageId):
            raise TypeError("lineage_id must be an ObservationLineageId")
        if not isinstance(self.version_id, VersionRef):
            raise TypeError("version_id must be a VersionRef")
        if not isinstance(self.knowledge, KnowledgeTimeline):
            raise TypeError("knowledge must be a KnowledgeTimeline")
        if not isinstance(self.revision, RevisionMetadata):
            raise TypeError("revision must be a RevisionMetadata")
        if self.version_id != self.revision.version_id:
            raise ValueError("version_id must match revision.version_id")
        if self.revision.revision_available_at < self.knowledge.availability.source_available_at:
            raise ValueError("revision_available_at must not be before source_available_at")
        if self.revision.revision_available_at > self.knowledge.recorded_at:
            raise ValueError("revision_available_at must not be after recorded_at")

    @classmethod
    def from_observation(cls, observation: NormalizedObservation) -> ObservationConflictEvidence:
        """Capture the exact identity and five-cutoff evidence for one observation version."""
        if not isinstance(observation, NormalizedObservation):
            raise TypeError("observation must be a NormalizedObservation")
        return cls(
            observation.observation_id,
            observation.lineage_id,
            observation.revision.version_id,
            observation.knowledge,
            observation.revision,
        )

    def is_knowledge_eligible(self, query: PointInTimeQuery) -> bool:
        """Return whether the referenced exact version is visible under every cutoff."""
        if not isinstance(query, PointInTimeQuery):
            raise TypeError("query must be a PointInTimeQuery")
        return query.knowledge_cutoffs.includes(self.knowledge, self.revision)


def _observation_conflict_evidence_key(
    evidence: ObservationConflictEvidence,
) -> tuple[str, str, str]:
    return evidence.lineage_id.value, evidence.version_id.value, evidence.observation_id.value


@dataclass(frozen=True, slots=True)
class ObservationConflict:
    """Versioned status over exact conflict evidence and its affected stable instruments."""

    conflict_id: ConflictId
    evidence: tuple[ObservationConflictEvidence, ...]
    status: ConflictStatus
    detail: str
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata
    affected_instrument_ids: tuple[InstrumentId, ...]
    resolution_note: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.conflict_id, ConflictId):
            raise TypeError("conflict_id must be a ConflictId")
        evidence = _require_tuple(self.evidence, field="evidence")
        if len(evidence) < 2:
            raise ValueError("evidence must contain at least two exact observation versions")
        if not all(isinstance(item, ObservationConflictEvidence) for item in evidence):
            raise TypeError("evidence must contain only ObservationConflictEvidence values")
        evidence_identities = tuple(
            (item.lineage_id, item.observation_id, item.version_id)
            for item in evidence
            if isinstance(item, ObservationConflictEvidence)
        )
        if len(set(evidence_identities)) != len(evidence_identities):
            raise ValueError("evidence must not contain duplicate exact observation versions")
        if not isinstance(self.status, ConflictStatus):
            raise TypeError("status must be a ConflictStatus")
        _require_text(self.detail, field="detail")
        if not isinstance(self.knowledge, KnowledgeTimeline):
            raise TypeError("knowledge must be a KnowledgeTimeline")
        if not isinstance(self.revision, RevisionMetadata):
            raise TypeError("revision must be a RevisionMetadata")
        if self.revision.revision_available_at < self.knowledge.availability.source_available_at:
            raise ValueError("revision_available_at must not be before source_available_at")
        if self.revision.revision_available_at > self.knowledge.recorded_at:
            raise ValueError("revision_available_at must not be after recorded_at")
        affected_instrument_ids = _require_tuple(
            self.affected_instrument_ids, field="affected_instrument_ids"
        )
        if not affected_instrument_ids:
            raise ValueError("affected_instrument_ids must not be empty")
        if not all(isinstance(item, InstrumentId) for item in affected_instrument_ids):
            raise TypeError("affected_instrument_ids must contain only InstrumentId values")
        typed_affected_instrument_ids = tuple(
            item for item in affected_instrument_ids if isinstance(item, InstrumentId)
        )
        if len(set(typed_affected_instrument_ids)) != len(typed_affected_instrument_ids):
            raise ValueError("affected_instrument_ids must not contain duplicates")
        if self.resolution_note is not None:
            _require_text(self.resolution_note, field="resolution_note")
        if (self.status is ConflictStatus.RESOLVED) != (self.resolution_note is not None):
            raise ValueError(
                "a resolved conflict requires a resolution_note and an unresolved one has none"
            )
        object.__setattr__(
            self,
            "evidence",
            tuple(sorted(evidence, key=_observation_conflict_evidence_key)),
        )
        object.__setattr__(
            self,
            "affected_instrument_ids",
            tuple(sorted(typed_affected_instrument_ids, key=lambda item: item.value)),
        )

    @property
    def observation_ids(self) -> tuple[NormalizedObservationId, ...]:
        """Return canonical observation identities referenced by the exact evidence."""
        return tuple(item.observation_id for item in self.evidence)

    def is_status_knowledge_eligible(self, query: PointInTimeQuery) -> bool:
        """Return whether this conflict-status version itself was knowable at the cutoffs."""
        if not isinstance(query, PointInTimeQuery):
            raise TypeError("query must be a PointInTimeQuery")
        return query.knowledge_cutoffs.includes(self.knowledge, self.revision)

    def is_knowledge_eligible(self, query: PointInTimeQuery) -> bool:
        """Return whether both status and every exact evidence version were knowable."""
        return self.is_status_knowledge_eligible(query) and all(
            item.is_knowledge_eligible(query) for item in self.evidence
        )


class RevisionConflictKind(StrEnum):
    """Collection-level revision failures that forbid winner selection."""

    MISSING_PREDECESSOR = "missing_predecessor"
    CYCLE = "cycle"
    BRANCH = "branch"
    MALFORMED = "malformed"


@dataclass(frozen=True, slots=True)
class RevisionConflict:
    """Explicit unresolved conflict produced when a revision collection is unsafe to select."""

    lineage_id: ObservationLineageId
    kind: RevisionConflictKind
    version_ids: tuple[VersionRef, ...]
    detail: str
    visible_versions: tuple[NormalizedObservation, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.lineage_id, ObservationLineageId):
            raise TypeError("lineage_id must be an ObservationLineageId")
        if not isinstance(self.kind, RevisionConflictKind):
            raise TypeError("kind must be a RevisionConflictKind")
        version_ids = _require_tuple(self.version_ids, field="version_ids")
        if not version_ids or not all(
            isinstance(version_id, VersionRef) for version_id in version_ids
        ):
            raise TypeError("version_ids must contain at least one VersionRef")
        if len(set(version_ids)) != len(version_ids):
            raise ValueError("version_ids must not contain duplicates")
        _require_text(self.detail, field="detail")
        visible_versions = self.visible_versions
        if not isinstance(visible_versions, tuple):
            raise TypeError("visible_versions must be a tuple")
        if not visible_versions or not all(
            isinstance(version, NormalizedObservation) for version in visible_versions
        ):
            raise TypeError("visible_versions must contain NormalizedObservation values")
        visible_version_ids = {version.revision.version_id for version in visible_versions}
        if visible_version_ids != set(version_ids):
            raise ValueError("visible_versions must exactly support version_ids")
        object.__setattr__(
            self,
            "version_ids",
            tuple(sorted(version_ids, key=lambda version_id: version_id.value)),
        )
        object.__setattr__(
            self,
            "visible_versions",
            tuple(sorted(visible_versions, key=normalized_observation_canonical_key)),
        )

    def is_knowledge_eligible(self, query: PointInTimeQuery) -> bool:
        """Return whether every version establishing this topology conflict was knowable."""
        if not isinstance(query, PointInTimeQuery):
            raise TypeError("query must be a PointInTimeQuery")
        return all(version.is_knowledge_eligible(query) for version in self.visible_versions)


@dataclass(frozen=True, slots=True)
class RevisionCollection:
    """All immutable versions of one observation lineage, validated before selection."""

    lineage_id: ObservationLineageId
    versions: tuple[NormalizedObservation, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.lineage_id, ObservationLineageId):
            raise TypeError("lineage_id must be an ObservationLineageId")
        versions = _require_tuple(self.versions, field="versions")
        if not versions:
            raise ValueError("versions must not be empty")
        if not all(isinstance(version, NormalizedObservation) for version in versions):
            raise TypeError("versions must contain only NormalizedObservation values")
        object.__setattr__(
            self,
            "versions",
            tuple(sorted(versions, key=normalized_observation_canonical_key)),
        )


@dataclass(frozen=True, slots=True)
class RevisionValidation:
    """A valid ordered history or an explicit unresolved conflict; never an implicit winner."""

    history: tuple[NormalizedObservation, ...] | None
    unresolved_conflict: RevisionConflict | None

    def __post_init__(self) -> None:
        if self.history is not None and self.unresolved_conflict is not None:
            raise ValueError("a revision validation cannot contain both history and conflict")
        if self.history is None and self.unresolved_conflict is None:
            raise ValueError("a revision validation requires history or an unresolved conflict")
        if self.history is not None:
            if not isinstance(self.history, tuple):
                raise TypeError("history must be a tuple")
            if not self.history or not all(
                isinstance(version, NormalizedObservation) for version in self.history
            ):
                raise TypeError("history must contain at least one NormalizedObservation")
        if self.unresolved_conflict is not None and not isinstance(
            self.unresolved_conflict, RevisionConflict
        ):
            raise TypeError("unresolved_conflict must be a RevisionConflict")


def _revision_conflict(
    collection: RevisionCollection, kind: RevisionConflictKind, detail: str
) -> RevisionValidation:
    version_ids = tuple(version.revision.version_id for version in collection.versions)
    unique_version_ids = tuple(dict.fromkeys(version_ids))
    return RevisionValidation(
        history=None,
        unresolved_conflict=RevisionConflict(
            collection.lineage_id, kind, unique_version_ids, detail, collection.versions
        ),
    )


def audit_revision_collection(collection: RevisionCollection) -> RevisionValidation:
    """Audit the complete stored history, independent of any historical query cutoff."""
    if not isinstance(collection, RevisionCollection):
        raise TypeError("collection must be a RevisionCollection")
    versions = collection.versions
    if any(version.lineage_id != collection.lineage_id for version in versions):
        return _revision_conflict(collection, RevisionConflictKind.MALFORMED, "lineage mismatch")
    version_ids = tuple(version.revision.version_id for version in versions)
    if len(set(version_ids)) != len(version_ids):
        return _revision_conflict(
            collection, RevisionConflictKind.MALFORMED, "duplicate version identity"
        )
    originals = tuple(
        version for version in versions if version.revision.kind is RevisionKind.ORIGINAL
    )
    if len(originals) != 1:
        return _revision_conflict(
            collection,
            RevisionConflictKind.MALFORMED,
            "collection must contain exactly one original",
        )
    by_id = {version.revision.version_id: version for version in versions}
    children: dict[VersionRef, list[NormalizedObservation]] = {
        version_id: [] for version_id in by_id
    }
    for version in versions:
        predecessor = version.revision.predecessor_version_id
        if predecessor is None:
            continue
        if predecessor not in by_id:
            return _revision_conflict(
                collection, RevisionConflictKind.MISSING_PREDECESSOR, "predecessor is absent"
            )
        if (
            version.revision.revision_available_at
            < by_id[predecessor].revision.revision_available_at
        ):
            return _revision_conflict(
                collection, RevisionConflictKind.MALFORMED, "revision availability regresses"
            )
        children[predecessor].append(version)
    if any(len(successors) > 1 for successors in children.values()):
        return _revision_conflict(
            collection, RevisionConflictKind.BRANCH, "multiple successor versions"
        )
    original = originals[0]
    ordered: list[NormalizedObservation] = [original]
    seen = {original.revision.version_id}
    current = original
    while children[current.revision.version_id]:
        successor = children[current.revision.version_id][0]
        successor_id = successor.revision.version_id
        if successor_id in seen:
            return _revision_conflict(
                collection, RevisionConflictKind.CYCLE, "cyclic predecessor chain"
            )
        seen.add(successor_id)
        ordered.append(successor)
        current = successor
    if len(seen) != len(versions):
        return _revision_conflict(
            collection,
            RevisionConflictKind.CYCLE,
            "version chain does not terminate at the original",
        )
    return RevisionValidation(tuple(ordered), None)


def validate_revision_collection(collection: RevisionCollection) -> RevisionValidation:
    """Backward-compatible name for complete-history revision integrity auditing."""
    return audit_revision_collection(collection)


def visible_revision_collection(
    collection: RevisionCollection, query: PointInTimeQuery
) -> RevisionCollection | None:
    """Return only versions known under every cutoff, before effective-time filtering."""
    if not isinstance(collection, RevisionCollection):
        raise TypeError("collection must be a RevisionCollection")
    if not isinstance(query, PointInTimeQuery):
        raise TypeError("query must be a PointInTimeQuery")
    visible = tuple(
        version for version in collection.versions if version.is_knowledge_eligible(query)
    )
    if not visible:
        return None
    return RevisionCollection(collection.lineage_id, visible)


@dataclass(frozen=True, slots=True)
class RevisionSelection:
    """A selected visible version, explicit unresolved conflict, or deliberate retraction/no-match."""

    observation: NormalizedObservation | None
    unresolved_conflict: RevisionConflict | None = None
    retracted: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.retracted, bool):
            raise TypeError("retracted must be a bool")
        if self.observation is not None and not isinstance(self.observation, NormalizedObservation):
            raise TypeError("observation must be a NormalizedObservation or None")
        if self.unresolved_conflict is not None and not isinstance(
            self.unresolved_conflict, RevisionConflict
        ):
            raise TypeError("unresolved_conflict must be a RevisionConflict or None")
        outcomes = sum(
            (self.observation is not None, self.unresolved_conflict is not None, self.retracted)
        )
        if outcomes > 1:
            raise ValueError(
                "a selection must contain at most one observation, conflict, or retraction"
            )


def select_revision_at(
    collection: RevisionCollection, query: PointInTimeQuery
) -> RevisionSelection:
    """Select from the known subgraph; later topology cannot change historical selection."""
    if not isinstance(query, PointInTimeQuery):
        raise TypeError("query must be a PointInTimeQuery")
    visible_collection = visible_revision_collection(collection, query)
    if visible_collection is None:
        return RevisionSelection(None)
    validation = audit_revision_collection(visible_collection)
    if validation.unresolved_conflict is not None:
        return RevisionSelection(None, validation.unresolved_conflict)
    assert validation.history is not None
    selected: NormalizedObservation | None = None
    for version in validation.history:
        if version.is_effective_at(query.effective_at):
            selected = version
    if selected is None:
        return RevisionSelection(None)
    if selected.revision.kind is RevisionKind.RETRACTION:
        return RevisionSelection(None, retracted=True)
    return RevisionSelection(selected)


@dataclass(frozen=True, slots=True)
class PointInTimeObservationSelection:
    """Visible normalized selections and preserved topology conflicts by lineage."""

    observations: tuple[NormalizedObservation, ...]
    unresolved_conflicts: tuple[RevisionConflict, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.observations, tuple) or not all(
            isinstance(observation, NormalizedObservation) for observation in self.observations
        ):
            raise TypeError("observations must be a tuple of NormalizedObservation values")
        if not isinstance(self.unresolved_conflicts, tuple) or not all(
            isinstance(conflict, RevisionConflict) for conflict in self.unresolved_conflicts
        ):
            raise TypeError("unresolved_conflicts must be a tuple of RevisionConflict values")


def select_observations_at(
    observations: tuple[NormalizedObservation, ...], query: PointInTimeQuery
) -> PointInTimeObservationSelection:
    """Resolve each lineage from its point-in-time-visible revision subgraph."""
    if not isinstance(observations, tuple):
        raise TypeError("observations must be a tuple")
    if not all(isinstance(observation, NormalizedObservation) for observation in observations):
        raise TypeError("observations must contain only NormalizedObservation values")
    if not isinstance(query, PointInTimeQuery):
        raise TypeError("query must be a PointInTimeQuery")
    grouped: dict[ObservationLineageId, list[NormalizedObservation]] = {}
    for observation in observations:
        grouped.setdefault(observation.lineage_id, []).append(observation)
    selected: list[NormalizedObservation] = []
    conflicts: list[RevisionConflict] = []
    for lineage_id in sorted(grouped, key=lambda value: value.value):
        selection = select_revision_at(
            RevisionCollection(lineage_id, tuple(grouped[lineage_id])), query
        )
        if selection.observation is not None:
            selected.append(selection.observation)
        elif selection.unresolved_conflict is not None:
            conflicts.append(selection.unresolved_conflict)
    return PointInTimeObservationSelection(tuple(selected), tuple(conflicts))


def select_point_in_time(
    observations: tuple[NormalizedObservation, ...], query: PointInTimeQuery
) -> PointInTimeObservationSelection:
    """Return selected records together with every preserved visible topology conflict."""
    return select_observations_at(observations, query)
