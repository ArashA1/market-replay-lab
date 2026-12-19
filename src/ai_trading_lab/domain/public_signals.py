"""Immutable public-signal acquisition envelopes; no scoring, recommendations, or orders.

The models in this module deliberately preserve untrusted source evidence and point-in-time
knowledge.  They do not extract sentiment, map tickers, make an alert actionable, or represent a
trading instruction.  Source adapters remain outside the domain and must convert their boundary
payloads explicitly.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from urllib.parse import urlsplit

from ai_trading_lab.domain.data import (
    Availability,
    ContentIdentity,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    NormalizedProvenance,
    QualityAssessment,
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
    PublicDocumentId,
    RawArtifactId,
    ReleaseFamilyId,
    SourceId,
    VersionRef,
)
from ai_trading_lab.domain.temporal import TimestampQuality, TimestampRole, UtcTimestamp


def _require_text(value: str, *, field: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if not value or value != value.strip():
        raise ValueError(f"{field} must be non-empty and contain no surrounding whitespace")


def _require_tuple[Value](value: tuple[Value, ...], *, field: str) -> tuple[Value, ...]:
    if not isinstance(value, tuple):
        raise TypeError(f"{field} must be a tuple")
    return value


class PublicSourceKind(StrEnum):
    """Approved M4 source families, all disabled until a future explicit connection decision."""

    SEC_EDGAR = "sec_edgar"
    BENZINGA = "benzinga"
    ISSUER_IR = "issuer_ir"
    WIRE_DISCOVERY = "wire_discovery"
    GOVERNMENT = "government"
    HOUSE = "house"
    SENATE = "senate"


class RawRetentionMode(StrEnum):
    """Whether exact acquired bytes are legally and contractually retained locally."""

    RETAIN_EXACT_BYTES = "retain_exact_bytes"
    METADATA_ONLY = "metadata_only"


class SourcePolicyEvidence(StrEnum):
    """Evidence state recorded by a predeclared public-source policy."""

    NO_EXTERNAL_ENTITLEMENT = "no_external_entitlement"
    SYNTHETIC_FIXTURE_ONLY = "synthetic_fixture_only"


class PublicSourcePolicy(StrEnum):
    """Closed set of source policies; callers cannot assert source terms ad hoc."""

    SEC_EDGAR_UNENTITLED = "sec_edgar_unentitled"
    BENZINGA_UNENTITLED = "benzinga_unentitled"
    ISSUER_IR_UNENTITLED = "issuer_ir_unentitled"
    WIRE_DISCOVERY_UNENTITLED = "wire_discovery_unentitled"
    GOVERNMENT_UNENTITLED = "government_unentitled"
    HOUSE_UNENTITLED = "house_unentitled"
    SENATE_UNENTITLED = "senate_unentitled"
    SYNTHETIC_METADATA_ONLY = "synthetic_metadata_only"
    SYNTHETIC_RETAIN_EXACT_BYTES = "synthetic_retain_exact_bytes"


@dataclass(frozen=True, slots=True)
class PublicSourcePolicyDefinition:
    """Immutable source, attribution, retention, and entitlement evidence for one policy."""

    policy: PublicSourcePolicy
    source_id: SourceId
    source_kind: PublicSourceKind
    allowed_hosts: tuple[str, ...]
    allowed_content_types: tuple[str, ...]
    max_content_bytes: int
    max_redirects: int
    retention: RawRetentionMode
    retention_terms_version: VersionRef
    evidence: SourcePolicyEvidence
    acquisition_enabled: bool


def _external_policy(
    policy: PublicSourcePolicy, source_id: str, source_kind: PublicSourceKind
) -> PublicSourcePolicyDefinition:
    """Declare an unentitled named source as metadata-only and disabled."""
    return PublicSourcePolicyDefinition(
        policy,
        SourceId(source_id),
        source_kind,
        (),
        (),
        1,
        0,
        RawRetentionMode.METADATA_ONLY,
        VersionRef("no-external-entitlement-v1"),
        SourcePolicyEvidence.NO_EXTERNAL_ENTITLEMENT,
        False,
    )


_PUBLIC_SOURCE_POLICY_DEFINITIONS: Mapping[PublicSourcePolicy, PublicSourcePolicyDefinition] = (
    MappingProxyType(
        {
            PublicSourcePolicy.SEC_EDGAR_UNENTITLED: _external_policy(
                PublicSourcePolicy.SEC_EDGAR_UNENTITLED, "sec-edgar", PublicSourceKind.SEC_EDGAR
            ),
            PublicSourcePolicy.BENZINGA_UNENTITLED: _external_policy(
                PublicSourcePolicy.BENZINGA_UNENTITLED, "benzinga", PublicSourceKind.BENZINGA
            ),
            PublicSourcePolicy.ISSUER_IR_UNENTITLED: _external_policy(
                PublicSourcePolicy.ISSUER_IR_UNENTITLED, "issuer-ir", PublicSourceKind.ISSUER_IR
            ),
            PublicSourcePolicy.WIRE_DISCOVERY_UNENTITLED: _external_policy(
                PublicSourcePolicy.WIRE_DISCOVERY_UNENTITLED,
                "wire-discovery",
                PublicSourceKind.WIRE_DISCOVERY,
            ),
            PublicSourcePolicy.GOVERNMENT_UNENTITLED: _external_policy(
                PublicSourcePolicy.GOVERNMENT_UNENTITLED,
                "government",
                PublicSourceKind.GOVERNMENT,
            ),
            PublicSourcePolicy.HOUSE_UNENTITLED: _external_policy(
                PublicSourcePolicy.HOUSE_UNENTITLED, "house", PublicSourceKind.HOUSE
            ),
            PublicSourcePolicy.SENATE_UNENTITLED: _external_policy(
                PublicSourcePolicy.SENATE_UNENTITLED, "senate", PublicSourceKind.SENATE
            ),
            PublicSourcePolicy.SYNTHETIC_METADATA_ONLY: PublicSourcePolicyDefinition(
                PublicSourcePolicy.SYNTHETIC_METADATA_ONLY,
                SourceId("synthetic-public-signal"),
                PublicSourceKind.ISSUER_IR,
                ("metadata.synthetic.test",),
                ("application/xml",),
                256,
                1,
                RawRetentionMode.METADATA_ONLY,
                VersionRef("synthetic-fixture-policy-v1"),
                SourcePolicyEvidence.SYNTHETIC_FIXTURE_ONLY,
                True,
            ),
            PublicSourcePolicy.SYNTHETIC_RETAIN_EXACT_BYTES: PublicSourcePolicyDefinition(
                PublicSourcePolicy.SYNTHETIC_RETAIN_EXACT_BYTES,
                SourceId("synthetic-exact-bytes"),
                PublicSourceKind.ISSUER_IR,
                ("exact-bytes.synthetic.test",),
                ("application/xml",),
                256,
                1,
                RawRetentionMode.RETAIN_EXACT_BYTES,
                VersionRef("synthetic-fixture-policy-v1"),
                SourcePolicyEvidence.SYNTHETIC_FIXTURE_ONLY,
                True,
            ),
        }
    )
)


def public_source_policy_definition(
    policy: PublicSourcePolicy,
) -> PublicSourcePolicyDefinition:
    """Return the immutable predeclared definition for one closed-set source policy."""
    if not isinstance(policy, PublicSourcePolicy):
        raise TypeError("policy must be a PublicSourcePolicy")
    return _PUBLIC_SOURCE_POLICY_DEFINITIONS[policy]


def source_policy_allows_reference(policy: PublicSourcePolicy, reference: SourceReference) -> bool:
    """Return whether a policy permits the inert HTTPS source reference exactly as recorded."""
    if not isinstance(reference, SourceReference):
        raise TypeError("reference must be a SourceReference")
    definition = public_source_policy_definition(policy)
    if reference.source_id != definition.source_id:
        return False
    parsed = urlsplit(reference.source_reference)
    try:
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme.casefold() == "https"
        and parsed.username is None
        and parsed.password is None
        and parsed.hostname is not None
        and port in {None, 443}
        and parsed.hostname.casefold() in definition.allowed_hosts
    )


class EarningsReleaseTiming(StrEnum):
    """Declared earnings-release timing; unknown remains explicit."""

    BMO = "bmo"
    AMC = "amc"
    UNKNOWN = "unknown"


class DisclosureKind(StrEnum):
    """Disclosure documents acquired in M4; interpretation remains a later milestone."""

    SEC_FORM_3 = "sec_form_3"
    SEC_FORM_4 = "sec_form_4"
    SEC_FORM_5 = "sec_form_5"
    SEC_FORM_144 = "sec_form_144"
    SEC_SCHEDULE_13D = "sec_schedule_13d"
    SEC_SCHEDULE_13G = "sec_schedule_13g"
    HOUSE_PTR = "house_ptr"
    SENATE_PTR = "senate_ptr"


@dataclass(frozen=True, slots=True)
class AcquisitionMetadata:
    """Response evidence retained even when source terms prohibit byte retention."""

    requested_at: UtcTimestamp
    requested_source: SourceReference
    final_source: SourceReference
    status_code: int
    content_type: str
    content: ContentIdentity
    byte_length: int
    redirects: tuple[SourceReference, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.requested_at, UtcTimestamp):
            raise TypeError("requested_at must be a UtcTimestamp")
        if not isinstance(self.requested_source, SourceReference):
            raise TypeError("requested_source must be a SourceReference")
        if not isinstance(self.final_source, SourceReference):
            raise TypeError("final_source must be a SourceReference")
        if not isinstance(self.status_code, int) or isinstance(self.status_code, bool):
            raise TypeError("status_code must be an integer")
        if not 200 <= self.status_code < 300:
            raise ValueError(
                "only successful response status codes may form an acquisition envelope"
            )
        _require_text(self.content_type, field="content_type")
        if self.content_type != self.content_type.lower():
            raise ValueError("content_type must be lowercase")
        if not isinstance(self.content, ContentIdentity):
            raise TypeError("content must be a ContentIdentity")
        if not isinstance(self.byte_length, int) or isinstance(self.byte_length, bool):
            raise TypeError("byte_length must be an integer")
        if self.byte_length < 0:
            raise ValueError("byte_length must not be negative")
        if self.content.byte_length != self.byte_length:
            raise ValueError("acquisition content identity byte length must equal byte_length")
        redirects = _require_tuple(self.redirects, field="redirects")
        if not all(isinstance(item, SourceReference) for item in redirects):
            raise TypeError("redirects must contain only SourceReference values")
        references = (
            self.requested_source.source_reference,
            *(item.source_reference for item in redirects),
            self.final_source.source_reference,
        )
        # A direct request legitimately has one identical requested/final reference.  Any
        # redirected route must retain every distinct hop so it cannot be reconstructed or
        # shortened by a caller that bypasses the transport adapter.
        if not redirects and self.requested_source == self.final_source:
            return
        if len(references) != len(set(references)):
            raise ValueError("redirects must not contain a loop or repeat the final source")

    @property
    def route(self) -> tuple[SourceReference, ...]:
        """Return the complete request-to-final route retained for policy validation."""
        return (self.requested_source, *self.redirects, self.final_source)

    @property
    def redirect_count(self) -> int:
        """Return redirects represented by the retained route, not an adapter-only count."""
        return len(self.redirects) + int(self.requested_source != self.final_source)


_DOCUMENT_TIMELINE_ROLES = frozenset(
    {
        TimestampRole.SOURCE_EVENT_AT,
        TimestampRole.SOURCE_PUBLISHED_AT,
        TimestampRole.CALENDAR_EVENT_AT,
        TimestampRole.TRANSACTION_AT,
        TimestampRole.DISCLOSED_AT,
        TimestampRole.FILING_ACCEPTED_AT,
        TimestampRole.FIRST_SEEN_AT,
        TimestampRole.PROVIDER_RECEIVED_AT,
        TimestampRole.AVAILABLE_AT,
        TimestampRole.INGESTED_AT,
        TimestampRole.PARSED_AT,
        TimestampRole.ALERTED_AT,
        TimestampRole.EFFECTIVE_AT,
        TimestampRole.REVISION_AT,
        TimestampRole.RECORDED_AT,
    }
)

_DOCUMENT_TIMELINE_SOURCE_EVIDENCE_ROLES = frozenset(
    {
        TimestampRole.CALENDAR_EVENT_AT,
        TimestampRole.TRANSACTION_AT,
        TimestampRole.DISCLOSED_AT,
        TimestampRole.FILING_ACCEPTED_AT,
    }
)


@dataclass(frozen=True, slots=True)
class DocumentTimeline:
    """Complete, quality-bearing timeline facts retained for one public document.

    The raw artifact owns availability, ingestion, recording, and source-side timestamp facts.
    This document-level wrapper binds those facts to the envelope while retaining optional local
    facts such as parsing and alert emission without pretending either is source availability.
    """

    facts: tuple[TimestampFact, ...]

    def __post_init__(self) -> None:
        facts = _require_tuple(self.facts, field="facts")
        if not all(isinstance(fact, TimestampFact) for fact in facts):
            raise TypeError("facts must contain only TimestampFact values")
        roles = tuple(fact.role for fact in facts)
        if len(roles) != len(set(roles)):
            raise ValueError("document timeline facts must not repeat a timestamp role")
        if set(roles) - _DOCUMENT_TIMELINE_ROLES:
            raise ValueError(
                "document timeline contains a timestamp role outside document evidence"
            )
        for fact in facts:
            if fact.role in _DOCUMENT_TIMELINE_SOURCE_EVIDENCE_ROLES:
                _require_source_timestamp_evidence(
                    fact,
                    field=f"document timeline {fact.role.value}",
                )
        object.__setattr__(self, "facts", tuple(sorted(facts, key=lambda fact: fact.role.value)))

    @classmethod
    def from_artifact(cls, artifact: RawArtifact) -> DocumentTimeline:
        """Create the minimum complete document timeline directly from immutable raw metadata."""
        if not isinstance(artifact, RawArtifact):
            raise TypeError("artifact must be a RawArtifact")
        return cls(
            (
                *artifact.source_timestamps,
                TimestampFact(
                    TimestampRole.AVAILABLE_AT,
                    artifact.availability.source_available_at,
                    artifact.availability.source_availability_quality,
                ),
                TimestampFact(
                    TimestampRole.INGESTED_AT,
                    artifact.availability.ingested_at,
                    TimestampQuality.KNOWN,
                ),
                TimestampFact(
                    TimestampRole.RECORDED_AT,
                    artifact.recorded_at,
                    TimestampQuality.KNOWN,
                ),
            )
        )

    def validate_against_artifact(self, artifact: RawArtifact) -> None:
        """Require raw-owned facts to agree exactly with the immutable raw artifact."""
        if not isinstance(artifact, RawArtifact):
            raise TypeError("artifact must be a RawArtifact")
        by_role = {fact.role: fact for fact in self.facts}
        expected = {fact.role: fact for fact in DocumentTimeline.from_artifact(artifact).facts}
        for role, fact in expected.items():
            if by_role.get(role) != fact:
                raise ValueError(
                    "document timeline must exactly retain raw artifact timeline facts"
                )
        source_published = by_role.get(TimestampRole.SOURCE_PUBLISHED_AT)
        if (
            source_published is not None
            and source_published.quality is TimestampQuality.KNOWN
            and artifact.availability.source_available_at < source_published.at
        ):
            raise ValueError("known source publication time must not be after source availability")

    def fact(self, role: TimestampRole) -> TimestampFact | None:
        """Return the uniquely retained fact for *role*, if that fact is known."""
        if not isinstance(role, TimestampRole):
            raise TypeError("role must be a TimestampRole")
        return next((fact for fact in self.facts if fact.role is role), None)


@dataclass(frozen=True, slots=True)
class PublicDocumentEnvelope:
    """A retained-or-metadata-only immutable public document and its raw provenance."""

    document_id: PublicDocumentId
    source_kind: PublicSourceKind
    artifact: RawArtifact
    retention: RawRetentionMode
    retention_terms_version: VersionRef
    acquisition: AcquisitionMetadata
    source_policy: PublicSourcePolicy
    raw_bytes: bytes | None = None
    timeline: DocumentTimeline | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.document_id, PublicDocumentId):
            raise TypeError("document_id must be a PublicDocumentId")
        if not isinstance(self.source_kind, PublicSourceKind):
            raise TypeError("source_kind must be a PublicSourceKind")
        if not isinstance(self.artifact, RawArtifact):
            raise TypeError("artifact must be a RawArtifact")
        if not isinstance(self.retention, RawRetentionMode):
            raise TypeError("retention must be a RawRetentionMode")
        if not isinstance(self.retention_terms_version, VersionRef):
            raise TypeError("retention_terms_version must be a VersionRef")
        if not isinstance(self.acquisition, AcquisitionMetadata):
            raise TypeError("acquisition must be AcquisitionMetadata")
        if not isinstance(self.source_policy, PublicSourcePolicy):
            raise TypeError("source_policy must be a PublicSourcePolicy")
        policy = public_source_policy_definition(self.source_policy)
        if self.source_kind is not policy.source_kind:
            raise ValueError("source_kind must match the predeclared source policy")
        if self.retention is not policy.retention:
            raise ValueError("retention must match the predeclared source policy")
        if self.retention_terms_version != policy.retention_terms_version:
            raise ValueError("retention terms must match the predeclared source policy")
        if self.artifact.source != self.acquisition.final_source:
            raise ValueError("artifact source must equal the acquired final source")
        if not source_policy_allows_reference(self.source_policy, self.artifact.source):
            raise ValueError("artifact source must match the predeclared source policy")
        if not all(
            source_policy_allows_reference(self.source_policy, reference)
            for reference in self.acquisition.route
        ):
            raise ValueError("acquisition route must match the predeclared source policy")
        if self.acquisition.content_type not in policy.allowed_content_types:
            raise ValueError(
                "acquisition content type is not allowed by the predeclared source policy"
            )
        if self.acquisition.byte_length > policy.max_content_bytes:
            raise ValueError("acquisition byte length exceeds the predeclared source policy")
        if self.acquisition.redirect_count > policy.max_redirects:
            raise ValueError("acquisition redirect count exceeds the predeclared source policy")
        if self.acquisition.byte_length != self.artifact.content.byte_length:
            raise ValueError("acquisition byte_length must equal raw content identity length")
        if self.acquisition.content != self.artifact.content:
            raise ValueError("acquisition content identity must equal raw content identity")
        if self.artifact.content_type != self.acquisition.content_type:
            raise ValueError("artifact content_type must equal acquisition content_type")
        if self.acquisition.requested_at > self.artifact.availability.ingested_at:
            raise ValueError("requested_at must not be after local ingestion")
        if self.retention is RawRetentionMode.RETAIN_EXACT_BYTES:
            if not isinstance(self.raw_bytes, bytes):
                raise ValueError("retained public documents require exact raw bytes")
            if ContentIdentity.from_bytes(self.raw_bytes) != self.artifact.content:
                raise ValueError("retained raw bytes must match immutable content identity")
        elif self.raw_bytes is not None:
            raise ValueError("metadata-only public documents must not retain raw bytes")
        timeline = self.timeline
        if timeline is None:
            timeline = DocumentTimeline.from_artifact(self.artifact)
            object.__setattr__(self, "timeline", timeline)
        elif not isinstance(timeline, DocumentTimeline):
            raise TypeError("timeline must be a DocumentTimeline or None")
        timeline.validate_against_artifact(self.artifact)

    @property
    def source_availability(self) -> Availability:
        """Expose explicit source/local availability without deriving it from document contents."""
        return self.artifact.availability


def _validate_document_knowledge(
    envelope: PublicDocumentEnvelope,
    knowledge: KnowledgeTimeline,
    revision: RevisionMetadata,
) -> None:
    if not isinstance(knowledge, KnowledgeTimeline):
        raise TypeError("knowledge must be a KnowledgeTimeline")
    if not isinstance(revision, RevisionMetadata):
        raise TypeError("revision must be a RevisionMetadata")
    raw_availability = envelope.artifact.availability
    if knowledge.availability.source_available_at < raw_availability.source_available_at:
        raise ValueError("knowledge must not predate source availability evidence")
    if knowledge.availability.ingested_at < raw_availability.ingested_at:
        raise ValueError("knowledge must not predate local ingestion evidence")
    if knowledge.recorded_at < envelope.artifact.recorded_at:
        raise ValueError("knowledge must not predate raw metadata recording")
    if revision.revision_available_at < knowledge.availability.source_available_at:
        raise ValueError("revision availability must not predate source availability")
    if revision.revision_available_at > knowledge.recorded_at:
        raise ValueError("revision availability must not be after knowledge recording")


def _require_source_timestamp_evidence(value: TimestampFact, *, field: str) -> None:
    """Fail closed when an M4 source fact loses its original timestamp evidence."""
    if value.original_text is None or value.original_timezone is None:
        raise ValueError(f"{field} must retain original source text and timezone evidence")


@dataclass(frozen=True, slots=True)
class EarningsCalendarEntry:
    """Immutable BMO/AMC calendar evidence without treating scheduled time as availability."""

    entry_id: EarningsCalendarEntryId
    lineage_id: EarningsCalendarLineageId
    issuer_id: IssuerId
    scheduled_for: TimestampFact
    release_timing: EarningsReleaseTiming
    document: PublicDocumentEnvelope
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata
    quality: QualityAssessment

    def __post_init__(self) -> None:
        if not isinstance(self.entry_id, EarningsCalendarEntryId):
            raise TypeError("entry_id must be an EarningsCalendarEntryId")
        if not isinstance(self.lineage_id, EarningsCalendarLineageId):
            raise TypeError("lineage_id must be an EarningsCalendarLineageId")
        if not isinstance(self.issuer_id, IssuerId):
            raise TypeError("issuer_id must be an IssuerId")
        if not isinstance(self.scheduled_for, TimestampFact):
            raise TypeError("scheduled_for must be a TimestampFact")
        if self.scheduled_for.role is not TimestampRole.CALENDAR_EVENT_AT:
            raise ValueError("scheduled_for must retain the CALENDAR_EVENT_AT timestamp role")
        _require_source_timestamp_evidence(self.scheduled_for, field="scheduled_for")
        if not isinstance(self.release_timing, EarningsReleaseTiming):
            raise TypeError("release_timing must be an EarningsReleaseTiming")
        if not isinstance(self.document, PublicDocumentEnvelope):
            raise TypeError("document must be a PublicDocumentEnvelope")
        _validate_document_knowledge(self.document, self.knowledge, self.revision)
        if not isinstance(self.quality, QualityAssessment):
            raise TypeError("quality must be a QualityAssessment")

    def is_knowledge_eligible(self, cutoffs: KnowledgeCutoffs) -> bool:
        """Use acquisition/revision evidence only; scheduled earnings time is never availability."""
        if not isinstance(cutoffs, KnowledgeCutoffs):
            raise TypeError("cutoffs must be KnowledgeCutoffs")
        return cutoffs.includes(self.knowledge, self.revision)


@dataclass(frozen=True, slots=True)
class EstimateVersion:
    """One immutable point-in-time consensus estimate revision, never a mutable latest value."""

    lineage_id: EstimateLineageId
    estimate_id: str
    metric: str
    fiscal_period: str
    value: Decimal | None
    document: PublicDocumentEnvelope
    provenance: NormalizedProvenance
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata
    quality: QualityAssessment

    def __post_init__(self) -> None:
        if not isinstance(self.lineage_id, EstimateLineageId):
            raise TypeError("lineage_id must be an EstimateLineageId")
        for value, field in (
            (self.estimate_id, "estimate_id"),
            (self.metric, "metric"),
            (self.fiscal_period, "fiscal_period"),
        ):
            _require_text(value, field=field)
        if self.value is not None and not isinstance(self.value, Decimal):
            raise TypeError("value must be a Decimal or None")
        if self.value is not None and not self.value.is_finite():
            raise ValueError("value must be a finite Decimal or None")
        if not isinstance(self.document, PublicDocumentEnvelope):
            raise TypeError("document must be a PublicDocumentEnvelope")
        if not isinstance(self.provenance, NormalizedProvenance):
            raise TypeError("provenance must be a NormalizedProvenance")
        bound_reference = RawArtifactReference.from_artifact(self.document.artifact)
        if tuple(
            reference
            for reference in self.provenance.raw_artifacts
            if reference.artifact_id == bound_reference.artifact_id
        ) != (bound_reference,):
            raise ValueError(
                "estimate provenance must exactly retain its bound document raw artifact reference"
            )
        self.provenance.validate_knowledge_timeline(self.knowledge)
        _validate_document_knowledge(self.document, self.knowledge, self.revision)
        if not isinstance(self.quality, QualityAssessment):
            raise TypeError("quality must be a QualityAssessment")

    def is_knowledge_eligible(self, cutoffs: KnowledgeCutoffs) -> bool:
        """Return visibility under all independent cutoffs, without selecting a latest revision."""
        if not isinstance(cutoffs, KnowledgeCutoffs):
            raise TypeError("cutoffs must be KnowledgeCutoffs")
        return cutoffs.includes(self.knowledge, self.revision)


def visible_estimate_versions(
    versions: tuple[EstimateVersion, ...], cutoffs: KnowledgeCutoffs
) -> tuple[EstimateVersion, ...]:
    """Return all visible immutable estimates without suppressing malformed observations."""
    versions = _require_tuple(versions, field="versions")
    if not all(isinstance(version, EstimateVersion) for version in versions):
        raise TypeError("versions must contain only EstimateVersion values")
    if not isinstance(cutoffs, KnowledgeCutoffs):
        raise TypeError("cutoffs must be KnowledgeCutoffs")
    return tuple(
        sorted(
            (version for version in versions if version.is_knowledge_eligible(cutoffs)),
            key=lambda version: (
                version.lineage_id.value,
                version.revision.revision_available_at,
                version.revision.version_id.value,
            ),
        )
    )


@dataclass(frozen=True, slots=True)
class ReleaseFamily:
    """Exact-content deduplication identity for copies of one syndicated public release."""

    family_id: ReleaseFamilyId
    member_documents: tuple[PublicDocumentEnvelope, ...]
    recorded_at: UtcTimestamp

    def __post_init__(self) -> None:
        if not isinstance(self.family_id, ReleaseFamilyId):
            raise TypeError("family_id must be a ReleaseFamilyId")
        members = _require_tuple(self.member_documents, field="member_documents")
        if not members or not all(isinstance(member, PublicDocumentEnvelope) for member in members):
            raise ValueError("member_documents must contain at least one PublicDocumentEnvelope")
        member_ids = tuple(member.document_id for member in members)
        if len(member_ids) != len(set(member_ids)):
            raise ValueError("member_documents must not repeat a document identity")
        content = members[0].artifact.content
        if any(member.artifact.content != content for member in members):
            raise ValueError(
                "an exact-content release family cannot group different document bytes"
            )
        if not isinstance(self.recorded_at, UtcTimestamp):
            raise TypeError("recorded_at must be a UtcTimestamp")
        if any(self.recorded_at < member.artifact.recorded_at for member in members):
            raise ValueError(
                "release family recording must not predate a member document recording"
            )
        object.__setattr__(
            self,
            "member_documents",
            tuple(sorted(members, key=lambda item: item.document_id.value)),
        )

    @property
    def content(self) -> ContentIdentity:
        """Return the exact shared content identity validated across every member."""
        return self.member_documents[0].artifact.content

    @property
    def member_document_ids(self) -> tuple[PublicDocumentId, ...]:
        """Expose the validated, deterministic member identities without a lossy parallel list."""
        return tuple(member.document_id for member in self.member_documents)


def build_exact_content_release_family(
    family_id: ReleaseFamilyId,
    documents: tuple[PublicDocumentEnvelope, ...],
    recorded_at: UtcTimestamp,
) -> ReleaseFamily:
    """Group exact byte-identical syndicated copies without asserting independent corroboration."""
    if not isinstance(family_id, ReleaseFamilyId):
        raise TypeError("family_id must be a ReleaseFamilyId")
    documents = _require_tuple(documents, field="documents")
    if not documents or not all(
        isinstance(document, PublicDocumentEnvelope) for document in documents
    ):
        raise ValueError("documents must contain at least one PublicDocumentEnvelope")
    if not isinstance(recorded_at, UtcTimestamp):
        raise TypeError("recorded_at must be a UtcTimestamp")
    return ReleaseFamily(
        family_id,
        documents,
        recorded_at,
    )


@dataclass(frozen=True, slots=True)
class DisclosureDocument:
    """A filing/disclosure envelope whose public availability is never inferred from event dates."""

    disclosure_id: DisclosureDocumentId
    lineage_id: DisclosureLineageId
    kind: DisclosureKind
    document: PublicDocumentEnvelope
    first_seen_at: TimestampFact
    transaction_at: TimestampFact | None
    disclosed_at: TimestampFact | None
    filing_accepted_at: TimestampFact | None
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata
    quality: QualityAssessment

    def __post_init__(self) -> None:
        if not isinstance(self.disclosure_id, DisclosureDocumentId):
            raise TypeError("disclosure_id must be a DisclosureDocumentId")
        if not isinstance(self.lineage_id, DisclosureLineageId):
            raise TypeError("lineage_id must be a DisclosureLineageId")
        if not isinstance(self.kind, DisclosureKind):
            raise TypeError("kind must be a DisclosureKind")
        if not isinstance(self.document, PublicDocumentEnvelope):
            raise TypeError("document must be a PublicDocumentEnvelope")
        if not isinstance(self.first_seen_at, TimestampFact):
            raise TypeError("first_seen_at must be a TimestampFact")
        if self.first_seen_at.role is not TimestampRole.FIRST_SEEN_AT:
            raise ValueError("first_seen_at must retain the FIRST_SEEN_AT timestamp role")
        for value, field, role in (
            (self.transaction_at, "transaction_at", TimestampRole.TRANSACTION_AT),
            (self.disclosed_at, "disclosed_at", TimestampRole.DISCLOSED_AT),
            (
                self.filing_accepted_at,
                "filing_accepted_at",
                TimestampRole.FILING_ACCEPTED_AT,
            ),
        ):
            if value is not None and not isinstance(value, TimestampFact):
                raise TypeError(f"{field} must be a TimestampFact or None")
            if value is not None and value.role is not role:
                raise ValueError(f"{field} must retain the {role.name} timestamp role")
            if value is not None:
                _require_source_timestamp_evidence(value, field=field)
        _validate_document_knowledge(self.document, self.knowledge, self.revision)
        if not isinstance(self.quality, QualityAssessment):
            raise TypeError("quality must be a QualityAssessment")

    def is_knowledge_eligible(self, cutoffs: KnowledgeCutoffs) -> bool:
        """Use source/local/revision evidence, never transaction, filing, or disclosure date."""
        if not isinstance(cutoffs, KnowledgeCutoffs):
            raise TypeError("cutoffs must be KnowledgeCutoffs")
        return cutoffs.includes(self.knowledge, self.revision)


type PublicSignalRevisionRecord = EstimateVersion | EarningsCalendarEntry | DisclosureDocument
type PublicSignalLineageId = EstimateLineageId | EarningsCalendarLineageId | DisclosureLineageId


def _public_signal_record_identity(record: PublicSignalRevisionRecord) -> str:
    if isinstance(record, EstimateVersion):
        return record.estimate_id
    if isinstance(record, EarningsCalendarEntry):
        return record.entry_id.value
    return record.disclosure_id.value


def _public_signal_record_key(record: PublicSignalRevisionRecord) -> tuple[str, object, str, str]:
    return (
        record.lineage_id.value,
        record.revision.revision_available_at,
        record.revision.version_id.value,
        _public_signal_record_identity(record),
    )


@dataclass(frozen=True, slots=True)
class PublicSignalRevisionConflict:
    """Visible retained M4 revisions whose topology prohibits a silent current-record winner."""

    record_type: str
    lineage_id: PublicSignalLineageId
    kind: RevisionConflictKind
    version_ids: tuple[VersionRef, ...]
    detail: str
    visible_records: tuple[PublicSignalRevisionRecord, ...]

    def __post_init__(self) -> None:
        _require_text(self.record_type, field="record_type")
        if self.record_type not in {"estimate", "earnings_calendar", "disclosure"}:
            raise ValueError("record_type must be estimate, earnings_calendar, or disclosure")
        if not isinstance(
            self.lineage_id,
            (EstimateLineageId, EarningsCalendarLineageId, DisclosureLineageId),
        ):
            raise TypeError("lineage_id must be an M4 public-signal lineage identifier")
        if not isinstance(self.kind, RevisionConflictKind):
            raise TypeError("kind must be a RevisionConflictKind")
        _require_text(self.detail, field="detail")
        records = _require_tuple(self.visible_records, field="visible_records")
        if not records or not all(
            isinstance(record, (EstimateVersion, EarningsCalendarEntry, DisclosureDocument))
            for record in records
        ):
            raise TypeError(
                "visible_records must contain at least one estimate, calendar entry, or disclosure"
            )
        if self.record_type == "estimate" and not all(
            isinstance(record, EstimateVersion) for record in records
        ):
            raise ValueError("estimate conflicts must retain only estimate versions")
        if self.record_type == "earnings_calendar" and not all(
            isinstance(record, EarningsCalendarEntry) for record in records
        ):
            raise ValueError("earnings-calendar conflicts must retain only calendar entries")
        if self.record_type == "disclosure" and not all(
            isinstance(record, DisclosureDocument) for record in records
        ):
            raise ValueError("disclosure conflicts must retain only disclosure documents")
        version_ids = _require_tuple(self.version_ids, field="version_ids")
        if not version_ids or not all(
            isinstance(version_id, VersionRef) for version_id in version_ids
        ):
            raise TypeError("version_ids must contain at least one VersionRef")
        expected_version_ids = tuple(
            sorted(
                {record.revision.version_id for record in records},
                key=lambda version_id: version_id.value,
            )
        )
        if set(version_ids) != set(expected_version_ids):
            raise ValueError("version_ids must exactly identify the retained conflicting records")
        object.__setattr__(self, "version_ids", expected_version_ids)
        object.__setattr__(
            self,
            "visible_records",
            tuple(sorted(records, key=_public_signal_record_key)),
        )


@dataclass(frozen=True, slots=True)
class PublicSignalRevisionValidation:
    """A complete ordered M4 history or its explicit unresolved topology conflict."""

    history: tuple[PublicSignalRevisionRecord, ...] | None
    unresolved_conflict: PublicSignalRevisionConflict | None

    def __post_init__(self) -> None:
        if (self.history is None) == (self.unresolved_conflict is None):
            raise ValueError("provide exactly one of history or unresolved_conflict")
        if self.history is not None:
            history = _require_tuple(self.history, field="history")
            if not history or not all(
                isinstance(record, (EstimateVersion, EarningsCalendarEntry, DisclosureDocument))
                for record in history
            ):
                raise TypeError(
                    "history must contain at least one estimate, calendar entry, or disclosure"
                )
        if self.unresolved_conflict is not None and not isinstance(
            self.unresolved_conflict, PublicSignalRevisionConflict
        ):
            raise TypeError("unresolved_conflict must be a PublicSignalRevisionConflict")


@dataclass(frozen=True, slots=True)
class EarningsCalendarSelection:
    """A terminal visible calendar revision or explicit topology conflict, never a silent winner."""

    entry: EarningsCalendarEntry | None
    unresolved_conflict: PublicSignalRevisionConflict | None = None
    retracted: bool = False

    def __post_init__(self) -> None:
        if self.entry is not None and not isinstance(self.entry, EarningsCalendarEntry):
            raise TypeError("entry must be an EarningsCalendarEntry or None")
        if self.unresolved_conflict is not None and not isinstance(
            self.unresolved_conflict, PublicSignalRevisionConflict
        ):
            raise TypeError("unresolved_conflict must be a PublicSignalRevisionConflict or None")
        if not isinstance(self.retracted, bool):
            raise TypeError("retracted must be a bool")
        if sum((self.entry is not None, self.unresolved_conflict is not None, self.retracted)) > 1:
            raise ValueError("a selection must contain at most one entry, conflict, or retraction")


@dataclass(frozen=True, slots=True)
class EstimateSelection:
    """A terminal visible estimate or an explicit unresolved topology conflict."""

    estimate: EstimateVersion | None
    unresolved_conflict: PublicSignalRevisionConflict | None = None
    retracted: bool = False

    def __post_init__(self) -> None:
        if self.estimate is not None and not isinstance(self.estimate, EstimateVersion):
            raise TypeError("estimate must be an EstimateVersion or None")
        if self.unresolved_conflict is not None and not isinstance(
            self.unresolved_conflict, PublicSignalRevisionConflict
        ):
            raise TypeError("unresolved_conflict must be a PublicSignalRevisionConflict or None")
        if not isinstance(self.retracted, bool):
            raise TypeError("retracted must be a bool")
        if (
            sum((self.estimate is not None, self.unresolved_conflict is not None, self.retracted))
            > 1
        ):
            raise ValueError(
                "a selection must contain at most one estimate, conflict, or retraction"
            )


@dataclass(frozen=True, slots=True)
class DisclosureSelection:
    """A terminal visible disclosure revision or explicit topology conflict, never a silent winner."""

    disclosure: DisclosureDocument | None
    unresolved_conflict: PublicSignalRevisionConflict | None = None
    retracted: bool = False

    def __post_init__(self) -> None:
        if self.disclosure is not None and not isinstance(self.disclosure, DisclosureDocument):
            raise TypeError("disclosure must be a DisclosureDocument or None")
        if self.unresolved_conflict is not None and not isinstance(
            self.unresolved_conflict, PublicSignalRevisionConflict
        ):
            raise TypeError("unresolved_conflict must be a PublicSignalRevisionConflict or None")
        if not isinstance(self.retracted, bool):
            raise TypeError("retracted must be a bool")
        if (
            sum((self.disclosure is not None, self.unresolved_conflict is not None, self.retracted))
            > 1
        ):
            raise ValueError(
                "a selection must contain at most one disclosure, conflict, or retraction"
            )


def _public_signal_revision_conflict(
    versions: tuple[PublicSignalRevisionRecord, ...],
    *,
    record_type: str,
    lineage_id: PublicSignalLineageId,
    kind: RevisionConflictKind,
    detail: str,
) -> PublicSignalRevisionValidation:
    return PublicSignalRevisionValidation(
        None,
        PublicSignalRevisionConflict(
            record_type,
            lineage_id,
            kind,
            tuple(
                sorted(
                    {record.revision.version_id for record in versions},
                    key=lambda version_id: version_id.value,
                )
            ),
            detail,
            versions,
        ),
    )


def _audit_public_signal_history(
    versions: tuple[PublicSignalRevisionRecord, ...],
    *,
    record_type: str,
    lineage_id: PublicSignalLineageId,
) -> PublicSignalRevisionValidation:
    """Audit every retained revision without deleting unsafe evidence or choosing a winner."""
    if any(record.lineage_id != lineage_id for record in versions):
        return _public_signal_revision_conflict(
            versions,
            record_type=record_type,
            lineage_id=lineage_id,
            kind=RevisionConflictKind.MALFORMED,
            detail="lineage identity mismatch",
        )
    if record_type == "estimate":
        estimate_versions = tuple(
            record for record in versions if isinstance(record, EstimateVersion)
        )
        if len(estimate_versions) != len(versions):
            return _public_signal_revision_conflict(
                versions,
                record_type=record_type,
                lineage_id=lineage_id,
                kind=RevisionConflictKind.MALFORMED,
                detail="mixed public-signal record types",
            )
        topology = {
            (record.estimate_id, record.metric, record.fiscal_period)
            for record in estimate_versions
        }
        if len(topology) != 1:
            return _public_signal_revision_conflict(
                versions,
                record_type=record_type,
                lineage_id=lineage_id,
                kind=RevisionConflictKind.MALFORMED,
                detail="estimate lineage changes estimate, metric, or fiscal period",
            )
    elif record_type == "earnings_calendar":
        calendar_versions = tuple(
            record for record in versions if isinstance(record, EarningsCalendarEntry)
        )
        if len(calendar_versions) != len(versions):
            return _public_signal_revision_conflict(
                versions,
                record_type=record_type,
                lineage_id=lineage_id,
                kind=RevisionConflictKind.MALFORMED,
                detail="mixed public-signal record types",
            )
        if any(record.issuer_id != calendar_versions[0].issuer_id for record in calendar_versions):
            return _public_signal_revision_conflict(
                versions,
                record_type=record_type,
                lineage_id=lineage_id,
                kind=RevisionConflictKind.MALFORMED,
                detail="calendar lineage changes issuer identity",
            )
    else:
        disclosure_versions = tuple(
            record for record in versions if isinstance(record, DisclosureDocument)
        )
        if len(disclosure_versions) != len(versions):
            return _public_signal_revision_conflict(
                versions,
                record_type=record_type,
                lineage_id=lineage_id,
                kind=RevisionConflictKind.MALFORMED,
                detail="mixed public-signal record types",
            )
        if any(record.kind is not disclosure_versions[0].kind for record in disclosure_versions):
            return _public_signal_revision_conflict(
                versions,
                record_type=record_type,
                lineage_id=lineage_id,
                kind=RevisionConflictKind.MALFORMED,
                detail="disclosure lineage changes disclosure kind",
            )
    version_ids = tuple(record.revision.version_id for record in versions)
    if len(set(version_ids)) != len(version_ids):
        return _public_signal_revision_conflict(
            versions,
            record_type=record_type,
            lineage_id=lineage_id,
            kind=RevisionConflictKind.MALFORMED,
            detail="duplicate revision version identity",
        )
    by_version = {record.revision.version_id: record for record in versions}
    children: dict[VersionRef, list[PublicSignalRevisionRecord]] = {
        version_id: [] for version_id in by_version
    }
    for record in versions:
        predecessor = record.revision.predecessor_version_id
        if predecessor is None:
            continue
        predecessor_record = by_version.get(predecessor)
        if predecessor_record is None:
            return _public_signal_revision_conflict(
                versions,
                record_type=record_type,
                lineage_id=lineage_id,
                kind=RevisionConflictKind.MISSING_PREDECESSOR,
                detail="predecessor revision is absent",
            )
        if (
            record.revision.revision_available_at
            < predecessor_record.revision.revision_available_at
        ):
            return _public_signal_revision_conflict(
                versions,
                record_type=record_type,
                lineage_id=lineage_id,
                kind=RevisionConflictKind.MALFORMED,
                detail="revision availability regresses",
            )
        children[predecessor].append(record)
    if any(len(successors) > 1 for successors in children.values()):
        return _public_signal_revision_conflict(
            versions,
            record_type=record_type,
            lineage_id=lineage_id,
            kind=RevisionConflictKind.BRANCH,
            detail="multiple successor revisions",
        )
    for root_version_id in sorted(by_version, key=lambda version_id: version_id.value):
        seen: set[VersionRef] = set()
        current_version_id = root_version_id
        while children[current_version_id]:
            if current_version_id in seen:
                return _public_signal_revision_conflict(
                    versions,
                    record_type=record_type,
                    lineage_id=lineage_id,
                    kind=RevisionConflictKind.CYCLE,
                    detail="cyclic predecessor chain",
                )
            seen.add(current_version_id)
            current_version_id = children[current_version_id][0].revision.version_id
        if current_version_id in seen:
            return _public_signal_revision_conflict(
                versions,
                record_type=record_type,
                lineage_id=lineage_id,
                kind=RevisionConflictKind.CYCLE,
                detail="cyclic predecessor chain",
            )
    originals = tuple(
        record for record in versions if record.revision.kind is RevisionKind.ORIGINAL
    )
    if len(originals) != 1:
        return _public_signal_revision_conflict(
            versions,
            record_type=record_type,
            lineage_id=lineage_id,
            kind=RevisionConflictKind.MALFORMED,
            detail="history must contain exactly one original revision",
        )
    ordered: list[PublicSignalRevisionRecord] = [originals[0]]
    current = originals[0]
    while children[current.revision.version_id]:
        current = children[current.revision.version_id][0]
        ordered.append(current)
    if len(ordered) != len(versions):
        return _public_signal_revision_conflict(
            versions,
            record_type=record_type,
            lineage_id=lineage_id,
            kind=RevisionConflictKind.CYCLE,
            detail="revision chain is disconnected from its original",
        )
    return PublicSignalRevisionValidation(tuple(ordered), None)


def audit_calendar_history(
    entries: tuple[EarningsCalendarEntry, ...],
) -> PublicSignalRevisionValidation:
    """Audit a complete retained calendar lineage without discarding malformed revisions."""
    entries = _require_tuple(entries, field="entries")
    if not entries or not all(isinstance(entry, EarningsCalendarEntry) for entry in entries):
        raise TypeError("entries must contain at least one EarningsCalendarEntry")
    first = entries[0]
    assert isinstance(first, EarningsCalendarEntry)
    return _audit_public_signal_history(
        entries,
        record_type="earnings_calendar",
        lineage_id=first.lineage_id,
    )


def audit_estimate_history(
    versions: tuple[EstimateVersion, ...],
) -> PublicSignalRevisionValidation:
    """Audit a retained estimate lineage without deleting malformed revisions."""
    versions = _require_tuple(versions, field="versions")
    if not versions or not all(isinstance(version, EstimateVersion) for version in versions):
        raise TypeError("versions must contain at least one EstimateVersion")
    first = versions[0]
    assert isinstance(first, EstimateVersion)
    return _audit_public_signal_history(
        versions,
        record_type="estimate",
        lineage_id=first.lineage_id,
    )


def validate_estimate_history(
    versions: tuple[EstimateVersion, ...],
) -> PublicSignalRevisionValidation:
    """Return the explicit retained-history result; malformed evidence is never discarded."""
    return audit_estimate_history(versions)


def audit_disclosure_history(
    disclosures: tuple[DisclosureDocument, ...],
) -> PublicSignalRevisionValidation:
    """Audit a complete retained disclosure lineage without discarding malformed revisions."""
    disclosures = _require_tuple(disclosures, field="disclosures")
    if not disclosures or not all(isinstance(item, DisclosureDocument) for item in disclosures):
        raise TypeError("disclosures must contain at least one DisclosureDocument")
    first = disclosures[0]
    assert isinstance(first, DisclosureDocument)
    return _audit_public_signal_history(
        disclosures,
        record_type="disclosure",
        lineage_id=first.lineage_id,
    )


def visible_calendar_entries(
    entries: tuple[EarningsCalendarEntry, ...], cutoffs: KnowledgeCutoffs
) -> tuple[EarningsCalendarEntry, ...]:
    """Return every five-cutoff-visible calendar revision, leaving topology selection to the domain."""
    entries = _require_tuple(entries, field="entries")
    if not all(isinstance(entry, EarningsCalendarEntry) for entry in entries):
        raise TypeError("entries must contain only EarningsCalendarEntry values")
    if not isinstance(cutoffs, KnowledgeCutoffs):
        raise TypeError("cutoffs must be a KnowledgeCutoffs")
    return tuple(
        sorted(
            (entry for entry in entries if entry.is_knowledge_eligible(cutoffs)),
            key=_public_signal_record_key,
        )
    )


def visible_disclosures(
    disclosures: tuple[DisclosureDocument, ...], cutoffs: KnowledgeCutoffs
) -> tuple[DisclosureDocument, ...]:
    """Return every five-cutoff-visible disclosure revision, leaving topology selection to the domain."""
    disclosures = _require_tuple(disclosures, field="disclosures")
    if not all(isinstance(item, DisclosureDocument) for item in disclosures):
        raise TypeError("disclosures must contain only DisclosureDocument values")
    if not isinstance(cutoffs, KnowledgeCutoffs):
        raise TypeError("cutoffs must be a KnowledgeCutoffs")
    return tuple(
        sorted(
            (item for item in disclosures if item.is_knowledge_eligible(cutoffs)),
            key=_public_signal_record_key,
        )
    )


def select_calendar_entry_at(
    entries: tuple[EarningsCalendarEntry, ...], cutoffs: KnowledgeCutoffs
) -> EarningsCalendarSelection:
    """Select only the terminal visible calendar revision, or retain an unresolved conflict."""
    visible = visible_calendar_entries(entries, cutoffs)
    if not visible:
        return EarningsCalendarSelection(None)
    validation = audit_calendar_history(visible)
    if validation.unresolved_conflict is not None:
        return EarningsCalendarSelection(None, validation.unresolved_conflict)
    assert validation.history is not None
    terminal = validation.history[-1]
    assert isinstance(terminal, EarningsCalendarEntry)
    if terminal.revision.kind is RevisionKind.RETRACTION:
        return EarningsCalendarSelection(None, retracted=True)
    return EarningsCalendarSelection(terminal)


def select_estimate_version_at(
    versions: tuple[EstimateVersion, ...], cutoffs: KnowledgeCutoffs
) -> EstimateSelection:
    """Select a terminal estimate only from the five-cutoff-visible revision subgraph."""
    visible = visible_estimate_versions(versions, cutoffs)
    if not visible:
        return EstimateSelection(None)
    validation = audit_estimate_history(visible)
    if validation.unresolved_conflict is not None:
        return EstimateSelection(None, validation.unresolved_conflict)
    assert validation.history is not None
    terminal = validation.history[-1]
    assert isinstance(terminal, EstimateVersion)
    if terminal.revision.kind is RevisionKind.RETRACTION:
        return EstimateSelection(None, retracted=True)
    return EstimateSelection(terminal)


def select_disclosure_at(
    disclosures: tuple[DisclosureDocument, ...], cutoffs: KnowledgeCutoffs
) -> DisclosureSelection:
    """Select only the terminal visible disclosure revision, or retain an unresolved conflict."""
    visible = visible_disclosures(disclosures, cutoffs)
    if not visible:
        return DisclosureSelection(None)
    validation = audit_disclosure_history(visible)
    if validation.unresolved_conflict is not None:
        return DisclosureSelection(None, validation.unresolved_conflict)
    assert validation.history is not None
    terminal = validation.history[-1]
    assert isinstance(terminal, DisclosureDocument)
    if terminal.revision.kind is RevisionKind.RETRACTION:
        return DisclosureSelection(None, retracted=True)
    return DisclosureSelection(terminal)


@dataclass(frozen=True, slots=True)
class PublicSignalBatch:
    """One inert acquisition result suitable only for provenance-bearing research storage."""

    documents: tuple[PublicDocumentEnvelope, ...] = ()
    calendar_entries: tuple[EarningsCalendarEntry, ...] = ()
    estimate_versions: tuple[EstimateVersion, ...] = ()
    release_families: tuple[ReleaseFamily, ...] = ()
    disclosures: tuple[DisclosureDocument, ...] = ()

    def __post_init__(self) -> None:
        values = (
            (self.documents, PublicDocumentEnvelope, "documents"),
            (self.calendar_entries, EarningsCalendarEntry, "calendar_entries"),
            (self.estimate_versions, EstimateVersion, "estimate_versions"),
            (self.release_families, ReleaseFamily, "release_families"),
            (self.disclosures, DisclosureDocument, "disclosures"),
        )
        for value, expected, field in values:
            records = _require_tuple(value, field=field)
            if not all(isinstance(record, expected) for record in records):
                raise TypeError(f"{field} must contain only {expected.__name__} values")
        document_ids = tuple(document.document_id for document in self.documents)
        if len(document_ids) != len(set(document_ids)):
            raise ValueError("documents must not repeat a document_id")
        calendar_entry_ids = tuple(entry.entry_id for entry in self.calendar_entries)
        if len(calendar_entry_ids) != len(set(calendar_entry_ids)):
            raise ValueError("calendar_entries must not repeat an entry_id")
        disclosure_ids = tuple(disclosure.disclosure_id for disclosure in self.disclosures)
        if len(disclosure_ids) != len(set(disclosure_ids)):
            raise ValueError("disclosures must not repeat a disclosure_id")
        document_by_id = {document.document_id: document for document in self.documents}
        nested_documents = (
            *(entry.document for entry in self.calendar_entries),
            *(estimate.document for estimate in self.estimate_versions),
            *(disclosure.document for disclosure in self.disclosures),
            *(member for family in self.release_families for member in family.member_documents),
        )
        for document in nested_documents:
            top_level = document_by_id.get(document.document_id)
            if top_level is None:
                raise ValueError(
                    "every nested document envelope must be present in batch documents"
                )
            if top_level != document:
                raise ValueError(
                    "the same public document identity must not carry different immutable payloads"
                )
        validate_release_family_content_closure(self.release_families)
        validate_raw_artifact_reference_closure(self.documents, self.estimate_versions)


def validate_release_family_content_closure(
    families: tuple[ReleaseFamily, ...],
    known_families: tuple[ReleaseFamily, ...] = (),
) -> tuple[ReleaseFamily, ...]:
    """Bind each exact immutable content identity to one global release family.

    A second family for the same content is rejected instead of becoming independent
    corroboration.  Repeated observation of the exact same immutable family is idempotent.
    """
    families = _require_tuple(families, field="families")
    known_families = _require_tuple(known_families, field="known_families")
    if not all(isinstance(family, ReleaseFamily) for family in families):
        raise TypeError("families must contain only ReleaseFamily values")
    if not all(isinstance(family, ReleaseFamily) for family in known_families):
        raise TypeError("known_families must contain only ReleaseFamily values")
    by_family_id: dict[ReleaseFamilyId, ReleaseFamily] = {}
    by_content: dict[ContentIdentity, ReleaseFamilyId] = {}
    for family in (*known_families, *families):
        previous_family = by_family_id.get(family.family_id)
        if previous_family is not None:
            if previous_family.content != family.content:
                raise ValueError("a release-family identity is already bound to different content")
            family = _extend_release_family(previous_family, family)
        previous_content = by_content.get(family.content)
        if previous_content is not None and previous_content != family.family_id:
            raise ValueError(
                "an exact content identity must belong to exactly one global release family"
            )
        by_family_id[family.family_id] = family
        by_content[family.content] = family.family_id
    return tuple(sorted(by_family_id.values(), key=lambda family: family.family_id.value))


def _extend_release_family(previous: ReleaseFamily, addition: ReleaseFamily) -> ReleaseFamily:
    """Join later exact-content syndication copies without rewriting prior membership evidence."""
    documents = {document.document_id: document for document in previous.member_documents}
    for document in addition.member_documents:
        existing = documents.get(document.document_id)
        if existing is not None and existing != document:
            raise ValueError(
                "a release-family member identity is already bound to different immutable content"
            )
        documents[document.document_id] = document
    return ReleaseFamily(
        previous.family_id,
        tuple(documents.values()),
        max(previous.recorded_at, addition.recorded_at),
    )


def validate_raw_artifact_reference_closure(
    documents: tuple[PublicDocumentEnvelope, ...],
    estimates: tuple[EstimateVersion, ...],
    known_artifacts: tuple[RawArtifact, ...] = (),
    known_references: tuple[RawArtifactReference, ...] = (),
) -> tuple[RawArtifactReference, ...]:
    """Require one immutable raw-reference closure for every reused raw-artifact identity.

    A nested estimate must bind the exact reference constructed from its envelope, rather than
    merely naming the same ``RawArtifactId``.  Complete envelopes additionally retain source,
    provenance, quality, timestamps, and content type.  Provenance-only references are retained in
    the same closure so a later append or reopen cannot silently change their content, availability,
    or recording evidence.
    """
    documents = _require_tuple(documents, field="documents")
    estimates = _require_tuple(estimates, field="estimates")
    known_artifacts = _require_tuple(known_artifacts, field="known_artifacts")
    known_references = _require_tuple(known_references, field="known_references")
    if not all(isinstance(document, PublicDocumentEnvelope) for document in documents):
        raise TypeError("documents must contain only PublicDocumentEnvelope values")
    if not all(isinstance(estimate, EstimateVersion) for estimate in estimates):
        raise TypeError("estimates must contain only EstimateVersion values")
    if not all(isinstance(artifact, RawArtifact) for artifact in known_artifacts):
        raise TypeError("known_artifacts must contain only RawArtifact values")
    if not all(isinstance(reference, RawArtifactReference) for reference in known_references):
        raise TypeError("known_references must contain only RawArtifactReference values")
    artifacts_by_id: dict[RawArtifactId, RawArtifact] = {}
    for artifact in (*known_artifacts, *(document.artifact for document in documents)):
        previous_artifact = artifacts_by_id.get(artifact.artifact_id)
        if previous_artifact is not None and previous_artifact != artifact:
            raise ValueError(
                "a raw artifact identity must retain exactly one complete immutable payload"
            )
        artifacts_by_id[artifact.artifact_id] = artifact
    references_by_id: dict[RawArtifactId, RawArtifactReference] = {}
    for reference in known_references:
        previous_reference = references_by_id.get(reference.artifact_id)
        if previous_reference is not None and previous_reference != reference:
            raise ValueError(
                "a raw artifact identity must retain exactly one complete immutable reference"
            )
        references_by_id[reference.artifact_id] = reference
    for artifact_id, artifact in artifacts_by_id.items():
        reference = RawArtifactReference.from_artifact(artifact)
        previous_reference = references_by_id.get(artifact_id)
        if previous_reference is not None and previous_reference != reference:
            raise ValueError(
                "a raw artifact identity must retain exactly one complete immutable reference"
            )
        references_by_id[artifact_id] = reference
    for estimate in estimates:
        bound_reference = RawArtifactReference.from_artifact(estimate.document.artifact)
        matching_references = tuple(
            reference
            for reference in estimate.provenance.raw_artifacts
            if reference.artifact_id == bound_reference.artifact_id
        )
        if matching_references != (bound_reference,):
            raise ValueError(
                "estimate provenance must exactly retain its bound document raw artifact reference"
            )
        for reference in estimate.provenance.raw_artifacts:
            known_artifact = artifacts_by_id.get(reference.artifact_id)
            if known_artifact is not None and reference != RawArtifactReference.from_artifact(
                known_artifact
            ):
                raise ValueError(
                    "estimate provenance must exactly retain a known complete raw artifact"
                )
            previous_reference = references_by_id.get(reference.artifact_id)
            if previous_reference is not None and previous_reference != reference:
                raise ValueError(
                    "a raw artifact identity must retain exactly one complete immutable reference"
                )
            references_by_id[reference.artifact_id] = reference
    return tuple(
        sorted(references_by_id.values(), key=lambda reference: reference.artifact_id.value)
    )
