"""Local-only provider evaluation and replay contract foundation for Milestone 6.

These types model provider applicability and evidence outcomes without a provider payload schema,
client operation, credential, subscription, or activation surface.  Local documentation and
synthetic records can exercise contract validity only.  Production eligibility is derived solely
from a future, separately authorized provider evaluation; it is unavailable in this M6 contract
foundation even when structurally complete sourced-evidence metadata is supplied.
"""

from __future__ import annotations

import re
from base64 import b64decode, b64encode
from dataclasses import dataclass
from enum import StrEnum
from unicodedata import category as unicode_category
from urllib.parse import unquote_plus

from ai_trading_lab.domain.data import KnowledgeCutoffs, KnowledgeTimeline, RevisionMetadata
from ai_trading_lab.domain.provenance import validate_inert_source_reference
from ai_trading_lab.domain.temporal import UtcTimestamp


def _require_text(value: str, *, field: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if not value or value != value.strip():
        raise ValueError(f"{field} must be non-empty and contain no surrounding whitespace")
    if len(value) > _MAX_M6_METADATA_TEXT_CHARACTERS:
        raise ValueError(f"{field} must not exceed {_MAX_M6_METADATA_TEXT_CHARACTERS} characters")


_ENTITLEMENT_BASIS_IDENTIFIER = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._/-]*(?::[A-Za-z0-9][A-Za-z0-9._/-]*)*"
)
_CREDENTIAL_EXACT_TERMS = frozenset(
    {
        "auth",
        "authentication",
        "authorization",
        "bearer",
        "credential",
        "credentials",
        "cookie",
        "jwt",
        "key",
        "oauth",
        "pass",
        "passwd",
        "password",
        "secret",
        "session",
        "sig",
        "signature",
        "signed",
        "token",
    }
)
_CREDENTIAL_COMPOUND_MARKERS = (
    "authentication",
    "authorization",
    "bearer",
    "credential",
    "credentials",
    "cookie",
    "jwt",
    "oauth",
    "passwd",
    "password",
    "secret",
    "session",
    "signature",
    "signed",
    "token",
)
_CREDENTIAL_KEY_COMPOUND_PREFIXES = frozenset(
    {
        "access",
        "api",
        "auth",
        "bearer",
        "client",
        "cookie",
        "jwt",
        "oauth",
        "private",
        "public",
        "session",
        "signing",
        "ssh",
    }
)
_CREDENTIAL_KEY_COMPOUNDS = frozenset(
    f"{prefix}{suffix}"
    for prefix in _CREDENTIAL_KEY_COMPOUND_PREFIXES
    for suffix in ("key", "keyid")
)
_COMPACT_JWT = re.compile(
    r"(?:^|[^A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{2,}\.[A-Za-z0-9_-]{2,}\.[A-Za-z0-9_-]{2,}(?:$|[^A-Za-z0-9_-])"
)
_SECRET_LIKE_KEY = re.compile(
    r"(?<![A-Za-z0-9])sk[_-]?live(?:[_-]?[A-Za-z0-9][A-Za-z0-9._-]*)?(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_OPENAI_PROJECT_KEY = re.compile(
    r"(?<![A-Za-z0-9])sk[_-]?proj[_-][A-Za-z0-9][A-Za-z0-9._-]{31,}(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_AWS_ACCESS_KEY_ID = re.compile(
    r"(?<![A-Z0-9])(?:A3T[A-Z0-9]|A(?:GPA|IDA|KIA|NPA|NVA|PKA|ROA|SIA))[A-Z0-9]{16}(?![A-Z0-9])"
)
_GITHUB_PERSONAL_ACCESS_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_])(?:gh[opusr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{82})(?![A-Za-z0-9_])"
)
_SLACK_TOKEN = re.compile(r"(?<![A-Za-z0-9-])xox[abprs]-[A-Za-z0-9-]{20,}(?![A-Za-z0-9-])")
_GOOGLE_API_KEY = re.compile(r"(?<![A-Za-z0-9_-])AIza[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])")
_COMMON_CREDENTIAL_VALUE_PATTERNS = (
    _AWS_ACCESS_KEY_ID,
    _GITHUB_PERSONAL_ACCESS_TOKEN,
    _SLACK_TOKEN,
    _GOOGLE_API_KEY,
)
_BASE64_TOKEN = re.compile(r"[A-Za-z0-9+/_-]{8,}={0,2}")
_MAX_CREDENTIAL_ENCODING_DEPTH = 16
_MAX_M6_METADATA_TEXT_CHARACTERS = 512


def _decode_credential_screening_value(value: str, *, field: str) -> str:
    """Decode percent encoding only to expose hidden credential-bearing content."""
    decoded = value
    for _ in range(_MAX_CREDENTIAL_ENCODING_DEPTH):
        next_value = unquote_plus(decoded)
        if next_value == decoded:
            return decoded
        decoded = next_value
    if unquote_plus(decoded) != decoded:
        raise ValueError(f"{field} uses excessive nested percent encoding")
    return decoded


def _decode_canonical_base64_text(value: str) -> str | None:
    """Return one canonical Base64/Base64url UTF-8 decoding, if *value* is plausible."""
    if len(value) < 8 or _BASE64_TOKEN.fullmatch(value) is None:
        return None
    try:
        encoded = value.encode("ascii")
    except UnicodeEncodeError:
        return None
    unpadded = encoded.rstrip(b"=")
    if not unpadded:
        return None
    padded = unpadded + b"=" * (-len(unpadded) % 4)
    for alternate_characters in (None, b"-_"):
        try:
            raw = b64decode(padded, altchars=alternate_characters, validate=True)
            decoded = raw.decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            continue
        canonical = b64encode(raw, altchars=alternate_characters)
        if encoded == canonical or (b"=" not in encoded and encoded == canonical.rstrip(b"=")):
            return decoded
    return None


def _canonical_base64_decodings(value: str, *, field: str) -> tuple[str, ...]:
    """Find every canonical Base64/Base64url substring in bounded M6 metadata text."""
    decoded_values: list[str] = []
    seen_candidates: set[str] = set()

    def append_decoding(candidate: str, *, is_wrapped_candidate: bool) -> None:
        if candidate in seen_candidates:
            return
        seen_candidates.add(candidate)
        decoded = _decode_canonical_base64_text(candidate)
        if decoded is None:
            return
        decoded = _decode_credential_screening_value(decoded, field=field)
        if is_wrapped_candidate and any(
            unicode_category(character) == "Cc" for character in decoded
        ):
            if not _contains_credential_bearing_material(decoded):
                return
        decoded_values.append(decoded)

    for match in _BASE64_TOKEN.finditer(value):
        token = match.group(0)
        for start in range(len(token) - 7):
            for end in range(start + 8, len(token) + 1):
                append_decoding(
                    token[start:end],
                    is_wrapped_candidate=start != 0 or end != len(token),
                )
    return tuple(decoded_values)


def _credential_screening_values(value: str, *, field: str) -> tuple[str, ...]:
    """Expose bounded percent and canonical Base64 layers for credential-only screening."""
    initial_values = (value, _decode_credential_screening_value(value, field=field))
    seen = set(initial_values)
    decoded_values = list(dict.fromkeys(initial_values))
    frontier = decoded_values
    for _ in range(_MAX_CREDENTIAL_ENCODING_DEPTH):
        next_frontier: list[str] = []
        for current in frontier:
            for decoded in _canonical_base64_decodings(current, field=field):
                if decoded not in seen:
                    seen.add(decoded)
                    decoded_values.append(decoded)
                    next_frontier.append(decoded)
        if not next_frontier:
            return tuple(decoded_values)
        frontier = next_frontier
    if any(_canonical_base64_decodings(current, field=field) for current in frontier):
        raise ValueError(f"{field} uses excessive nested base64 encoding")
    return tuple(decoded_values)


def _credential_semantics(value: str) -> bool:
    """Recognize credential labels and values without matching arbitrary short substrings."""
    separated = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", value)
    separated = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", separated)
    separated = re.sub(r"([A-Za-z])([0-9])", r"\1_\2", separated)
    separated = re.sub(r"([0-9])([A-Za-z])", r"\1_\2", separated)
    parts = tuple(
        part for part in re.sub(r"[^a-z0-9]+", "_", separated.casefold()).split("_") if part
    )
    semantic_parts = tuple(part for part in parts if not part.isdecimal())
    collapsed = "".join(semantic_parts)
    return (
        any(part in _CREDENTIAL_EXACT_TERMS for part in semantic_parts)
        or any(marker in collapsed for marker in _CREDENTIAL_COMPOUND_MARKERS)
        or any(compound in collapsed for compound in _CREDENTIAL_KEY_COMPOUNDS)
    )


def _contains_credential_bearing_material(value: str) -> bool:
    """Recognize credential values while retaining inert labels without credential semantics."""
    return (
        _COMPACT_JWT.search(value) is not None
        or _SECRET_LIKE_KEY.search(value) is not None
        or _OPENAI_PROJECT_KEY.search(value) is not None
        or _credential_semantics(value)
        or any(pattern.search(value) is not None for pattern in _COMMON_CREDENTIAL_VALUE_PATTERNS)
    )


def _validate_credential_free_inert_value(value: str, *, field: str) -> str:
    """Reject credential-shaped identifiers, parameter names, and encoded values."""
    _require_text(value, field=field)
    decoded = _decode_credential_screening_value(value, field=field)
    for screening_value in _credential_screening_values(value, field=field):
        if _contains_credential_bearing_material(screening_value):
            raise ValueError(f"{field} must not contain credential-bearing material")
        if any(unicode_category(character) == "Cc" for character in screening_value):
            raise ValueError(f"{field} must not contain control characters")
    return decoded


def _validate_inert_entitlement_basis(value: str) -> None:
    """Accept only a non-secret entitlement reference/category, never credential material."""
    decoded = _validate_credential_free_inert_value(value, field="entitlement_basis")
    if not _ENTITLEMENT_BASIS_IDENTIFIER.fullmatch(decoded):
        raise ValueError("entitlement_basis must be an inert reference/category identifier")


def _validate_inert_provenance_reference(value: str) -> None:
    """Apply the shared URI policy plus M6 credential-form screening to provenance metadata."""
    _require_text(value, field="provenance_reference")
    validate_inert_source_reference(value)
    _validate_credential_free_inert_value(value, field="provenance_reference")


def _validate_credential_free_revision_metadata(revision: RevisionMetadata) -> None:
    """Screen only M6 nested revision references without broadening generic identity validation."""
    _validate_credential_free_inert_value(revision.version_id.value, field="revision.version_id")
    if revision.predecessor_version_id is not None:
        _validate_credential_free_inert_value(
            revision.predecessor_version_id.value,
            field="revision.predecessor_version_id",
        )


class ProviderCandidate(StrEnum):
    """The fixed M6 comparison labels, without a provider adapter or activation state."""

    ALPACA_FREE = "alpaca_free"
    FMP_BASIC = "fmp_basic"
    SEC_EDGAR = "sec_edgar"
    ISSUER_IR = "issuer_ir"


class ProviderCapability(StrEnum):
    """Generic roles a future composite stack must evidence before production use."""

    COVERAGE = "coverage"
    POINT_IN_TIME_TIMESTAMPS = "point_in_time_timestamps"
    EARNINGS_TIMING = "earnings_timing"
    ESTIMATE_HISTORY = "estimate_history"
    NEWS_LATENCY = "news_latency"
    CORPORATE_ACTIONS = "corporate_actions"
    RATE_LIMITS = "rate_limits"
    PROVENANCE = "provenance"
    ENTITLEMENT = "entitlement"


class ProviderEvidenceState(StrEnum):
    """A non-inferred evidence status; unknown and unavailable always block use."""

    SUPPORTED = "supported"
    UNKNOWN = "unknown"
    UNAVAILABLE = "unavailable"


class ProviderEvidenceOrigin(StrEnum):
    """Evidence origin, deliberately separated from an external connection operation."""

    LOCAL_DOCUMENTATION_METADATA = "local_documentation_metadata"
    LOCAL_SYNTHETIC_REPLAY = "local_synthetic_replay"
    SOURCED_EMPIRICAL = "sourced_empirical"


class ReplayMateriality(StrEnum):
    """Retained local replay significance, not a valuation or trading conclusion."""

    CONTEXTUAL = "contextual"
    MATERIAL = "material"


class ProviderReplayExclusion(StrEnum):
    """Explainable deterministic reasons a replay record cannot qualify for a stated outcome."""

    AFTER_KNOWLEDGE_CUTOFF = "after_knowledge_cutoff"
    EVIDENCE_UNKNOWN = "evidence_unknown"
    EVIDENCE_UNAVAILABLE = "evidence_unavailable"
    PROVENANCE_UNKNOWN = "provenance_unknown"
    PROVENANCE_UNAVAILABLE = "provenance_unavailable"
    ENTITLEMENT_UNKNOWN = "entitlement_unknown"
    ENTITLEMENT_UNAVAILABLE = "entitlement_unavailable"
    PROVIDER_CONTRACT_BLOCKED = "provider_contract_blocked"
    REPLAY_RECORD_EMPIRICAL_EVIDENCE_INCOMPLETE = "replay_record_empirical_evidence_incomplete"
    PROVIDER_EMPIRICAL_EVIDENCE_INCOMPLETE = "provider_empirical_evidence_incomplete"


@dataclass(frozen=True, slots=True)
class EmpiricalEvidenceDetails:
    """Required local metadata for a sourced empirical evidence record; never a payload."""

    provenance_reference: str
    entitlement_basis: str
    observed_at: UtcTimestamp

    def __post_init__(self) -> None:
        _validate_inert_provenance_reference(self.provenance_reference)
        _validate_inert_entitlement_basis(self.entitlement_basis)
        if not isinstance(self.observed_at, UtcTimestamp):
            raise TypeError("observed_at must be a UtcTimestamp")


@dataclass(frozen=True, slots=True)
class ProviderReplayQuery:
    """A five-cutoff query whose cutoff values cannot postdate its as-of instant."""

    as_of: UtcTimestamp
    cutoffs: KnowledgeCutoffs

    def __post_init__(self) -> None:
        if not isinstance(self.as_of, UtcTimestamp):
            raise TypeError("as_of must be a UtcTimestamp")
        if not isinstance(self.cutoffs, KnowledgeCutoffs):
            raise TypeError("cutoffs must be a KnowledgeCutoffs")
        cutoff_values = (
            self.cutoffs.source_availability_cutoff,
            self.cutoffs.local_ingestion_cutoff,
            self.cutoffs.revision_availability_cutoff,
            self.cutoffs.normalized_parsing_cutoff,
            self.cutoffs.recording_cutoff,
        )
        if any(cutoff > self.as_of for cutoff in cutoff_values):
            raise ValueError("all knowledge cutoffs must be no later than as_of")


@dataclass(frozen=True, slots=True)
class ProviderCapabilityEvidence:
    """One bounded assessment of an applicable capability, with no inferred provider assertion."""

    provider: ProviderCandidate
    capability: ProviderCapability
    state: ProviderEvidenceState
    origin: ProviderEvidenceOrigin
    evidence_label: str
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata
    empirical_details: EmpiricalEvidenceDetails | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.provider, ProviderCandidate):
            raise TypeError("provider must be a ProviderCandidate")
        if not isinstance(self.capability, ProviderCapability):
            raise TypeError("capability must be a ProviderCapability")
        if not isinstance(self.state, ProviderEvidenceState):
            raise TypeError("state must be a ProviderEvidenceState")
        if not isinstance(self.origin, ProviderEvidenceOrigin):
            raise TypeError("origin must be a ProviderEvidenceOrigin")
        _validate_credential_free_inert_value(self.evidence_label, field="evidence_label")
        if not isinstance(self.knowledge, KnowledgeTimeline):
            raise TypeError("knowledge must be a KnowledgeTimeline")
        if not isinstance(self.revision, RevisionMetadata):
            raise TypeError("revision must be a RevisionMetadata")
        _validate_credential_free_revision_metadata(self.revision)
        if self.empirical_details is not None and not isinstance(
            self.empirical_details, EmpiricalEvidenceDetails
        ):
            raise TypeError("empirical_details must be an EmpiricalEvidenceDetails or None")
        if (
            self.origin is ProviderEvidenceOrigin.SOURCED_EMPIRICAL
            and self.empirical_details is None
        ):
            raise ValueError("sourced empirical evidence requires empirical_details")
        if (
            self.origin is not ProviderEvidenceOrigin.SOURCED_EMPIRICAL
            and self.empirical_details is not None
        ):
            raise ValueError("only sourced empirical evidence may carry empirical_details")
        _validate_revision_causality(self.knowledge, self.revision)
        if self.empirical_details is not None:
            if self.empirical_details.observed_at < self.knowledge.availability.source_available_at:
                raise ValueError("observed_at must not be before source_available_at")
            if self.empirical_details.observed_at > self.knowledge.recorded_at:
                raise ValueError("observed_at must be no later than recorded_at")

    def is_contract_valid_at(self, query: ProviderReplayQuery) -> bool:
        """Return whether this record is supported and visible for local contract exercise."""
        if not isinstance(query, ProviderReplayQuery):
            raise TypeError("query must be a ProviderReplayQuery")
        return self.state is ProviderEvidenceState.SUPPORTED and query.cutoffs.includes(
            self.knowledge, self.revision
        )

    def has_complete_empirical_evidence_at(self, query: ProviderReplayQuery) -> bool:
        """Check only structural sourced-evidence completeness, never an empirical test result."""
        return (
            self.origin is ProviderEvidenceOrigin.SOURCED_EMPIRICAL
            and self.empirical_details is not None
            and self.is_contract_valid_at(query)
        )


@dataclass(frozen=True, slots=True)
class ProviderEvaluation:
    """Applicable capability evidence for one candidate, not a coverage or suitability claim."""

    provider: ProviderCandidate
    applicable_capabilities: tuple[ProviderCapability, ...]
    capabilities: tuple[ProviderCapabilityEvidence, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.provider, ProviderCandidate):
            raise TypeError("provider must be a ProviderCandidate")
        if not isinstance(self.applicable_capabilities, tuple) or not all(
            isinstance(capability, ProviderCapability)
            for capability in self.applicable_capabilities
        ):
            raise TypeError("applicable_capabilities must contain only ProviderCapability values")
        if not self.applicable_capabilities:
            raise ValueError("each provider must declare at least one applicable capability")
        canonical_applicability = tuple(
            capability
            for capability in ProviderCapability
            if capability in self.applicable_capabilities
        )
        if self.applicable_capabilities != canonical_applicability:
            raise ValueError("applicable_capabilities must be unique and in canonical order")
        if not isinstance(self.capabilities, tuple) or not all(
            isinstance(item, ProviderCapabilityEvidence) for item in self.capabilities
        ):
            raise TypeError("capabilities must contain only ProviderCapabilityEvidence values")
        if any(item.provider is not self.provider for item in self.capabilities):
            raise ValueError("capability evidence must match its provider")
        actual = tuple(item.capability for item in self.capabilities)
        if actual != self.applicable_capabilities:
            raise ValueError(
                "capabilities must exactly match applicable_capabilities in canonical order"
            )

    def blocked_capabilities_at(self, query: ProviderReplayQuery) -> tuple[ProviderCapability, ...]:
        """Return applicable capabilities blocked from local contract validity."""
        if not isinstance(query, ProviderReplayQuery):
            raise TypeError("query must be a ProviderReplayQuery")
        return tuple(
            evidence.capability
            for evidence in self.capabilities
            if not evidence.is_contract_valid_at(query)
        )

    def empirical_evidence_incomplete_capabilities_at(
        self, query: ProviderReplayQuery
    ) -> tuple[ProviderCapability, ...]:
        """Return applicable capabilities lacking structurally complete sourced evidence."""
        if not isinstance(query, ProviderReplayQuery):
            raise TypeError("query must be a ProviderReplayQuery")
        return tuple(
            evidence.capability
            for evidence in self.capabilities
            if not evidence.has_complete_empirical_evidence_at(query)
        )

    def is_contract_valid_at(self, query: ProviderReplayQuery) -> bool:
        """Local contract validity is distinct from production eligibility."""
        return not self.blocked_capabilities_at(query)

    def has_complete_empirical_evidence_at(self, query: ProviderReplayQuery) -> bool:
        """Report structural evidence completeness without asserting an empirical test occurred."""
        return not self.empirical_evidence_incomplete_capabilities_at(query)


@dataclass(frozen=True, slots=True)
class ProviderEvaluationOutcome:
    """One provider-level outcome that explicitly separates contract and empirical states."""

    evaluation: ProviderEvaluation
    query: ProviderReplayQuery

    def __post_init__(self) -> None:
        if not isinstance(self.evaluation, ProviderEvaluation):
            raise TypeError("evaluation must be a ProviderEvaluation")
        if not isinstance(self.query, ProviderReplayQuery):
            raise TypeError("query must be a ProviderReplayQuery")

    @property
    def provider(self) -> ProviderCandidate:
        return self.evaluation.provider

    @property
    def applicable_capabilities(self) -> tuple[ProviderCapability, ...]:
        return self.evaluation.applicable_capabilities

    @property
    def contract_blocked_capabilities(self) -> tuple[ProviderCapability, ...]:
        return self.evaluation.blocked_capabilities_at(self.query)

    @property
    def empirical_evidence_incomplete_capabilities(self) -> tuple[ProviderCapability, ...]:
        return self.evaluation.empirical_evidence_incomplete_capabilities_at(self.query)

    @property
    def contract_valid(self) -> bool:
        return self.evaluation.is_contract_valid_at(self.query)

    @property
    def empirical_evidence_complete(self) -> bool:
        """Expose structural sourced-evidence completeness, not a provider test conclusion."""
        return self.evaluation.has_complete_empirical_evidence_at(self.query)

    @property
    def production_usable(self) -> bool:
        """Fail closed while REQ-PROVIDER-006 source-specific authorization is deferred."""
        return False


@dataclass(frozen=True, slots=True)
class CompositeProviderStackOutcome:
    """A four-label stack outcome whose roles must be covered by applicable empirical evidence."""

    bakeoff: ProviderBakeoff
    query: ProviderReplayQuery
    provider_outcomes: tuple[ProviderEvaluationOutcome, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.bakeoff, ProviderBakeoff):
            raise TypeError("bakeoff must be a ProviderBakeoff")
        if not isinstance(self.query, ProviderReplayQuery):
            raise TypeError("query must be a ProviderReplayQuery")
        if not isinstance(self.provider_outcomes, tuple) or not all(
            isinstance(outcome, ProviderEvaluationOutcome) for outcome in self.provider_outcomes
        ):
            raise TypeError("provider_outcomes must contain only ProviderEvaluationOutcome values")
        if (
            tuple(outcome.evaluation for outcome in self.provider_outcomes)
            != self.bakeoff.evaluations
        ):
            raise ValueError(
                "provider_outcomes must retain the bakeoff evaluations in canonical order"
            )
        if any(outcome.query != self.query for outcome in self.provider_outcomes):
            raise ValueError("provider_outcomes must use the composite query")

    @property
    def uncovered_capabilities(self) -> tuple[ProviderCapability, ...]:
        """Return generic roles no provider has declared applicable in this local configuration."""
        applicable = {
            capability
            for outcome in self.provider_outcomes
            for capability in outcome.applicable_capabilities
        }
        return tuple(
            capability for capability in ProviderCapability if capability not in applicable
        )

    @property
    def contract_blocked_capabilities(self) -> tuple[ProviderCapability, ...]:
        """Return covered roles for which no applicable record is locally contract-valid."""
        return tuple(
            capability
            for capability in ProviderCapability
            if capability not in self.uncovered_capabilities
            and not any(
                evidence.capability is capability and evidence.is_contract_valid_at(self.query)
                for outcome in self.provider_outcomes
                for evidence in outcome.evaluation.capabilities
            )
        )

    @property
    def empirical_evidence_incomplete_capabilities(self) -> tuple[ProviderCapability, ...]:
        """Return covered roles without structurally complete sourced evidence."""
        return tuple(
            capability
            for capability in ProviderCapability
            if capability not in self.uncovered_capabilities
            and not any(
                evidence.capability is capability
                and evidence.has_complete_empirical_evidence_at(self.query)
                for outcome in self.provider_outcomes
                for evidence in outcome.evaluation.capabilities
            )
        )

    @property
    def contract_eligible(self) -> bool:
        return not self.uncovered_capabilities and not self.contract_blocked_capabilities

    @property
    def empirical_evidence_complete(self) -> bool:
        """Report evidence completeness without asserting a tested or authorized source stack."""
        return (
            not self.uncovered_capabilities and not self.empirical_evidence_incomplete_capabilities
        )

    @property
    def production_usable(self) -> bool:
        """Fail closed while REQ-PROVIDER-006 source-specific authorization is deferred."""
        return False


@dataclass(frozen=True, slots=True)
class ProviderBakeoff:
    """The complete M6 local comparison set, ordered for deterministic outcome reporting."""

    evaluations: tuple[ProviderEvaluation, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.evaluations, tuple):
            raise TypeError("evaluations must be a tuple")
        if not all(isinstance(item, ProviderEvaluation) for item in self.evaluations):
            raise TypeError("evaluations must contain only ProviderEvaluation values")
        if tuple(item.provider for item in self.evaluations) != tuple(ProviderCandidate):
            raise ValueError(
                "evaluations must contain every M6 provider candidate in canonical order"
            )

    def evaluation_for(self, provider: ProviderCandidate) -> ProviderEvaluation:
        """Return the retained evaluation for one known comparison label."""
        if not isinstance(provider, ProviderCandidate):
            raise TypeError("provider must be a ProviderCandidate")
        return self.evaluations[tuple(ProviderCandidate).index(provider)]

    def provider_outcomes_at(
        self, query: ProviderReplayQuery
    ) -> tuple[ProviderEvaluationOutcome, ...]:
        """Return every candidate's explicit contract/empirical evidence outcome."""
        if not isinstance(query, ProviderReplayQuery):
            raise TypeError("query must be a ProviderReplayQuery")
        return tuple(
            ProviderEvaluationOutcome(evaluation, query) for evaluation in self.evaluations
        )

    def composite_outcome_at(self, query: ProviderReplayQuery) -> CompositeProviderStackOutcome:
        """Evaluate the necessary generic roles across all four local comparison labels."""
        return CompositeProviderStackOutcome(self, query, self.provider_outcomes_at(query))


@dataclass(frozen=True, slots=True)
class ProviderReplayEvidence:
    """Metadata-only replay evidence; it contains no provider response, price, or document payload."""

    evidence_id: str
    subject_label: str
    provider: ProviderCandidate
    materiality: ReplayMateriality
    state: ProviderEvidenceState
    origin: ProviderEvidenceOrigin
    provenance_state: ProviderEvidenceState
    entitlement_state: ProviderEvidenceState
    knowledge: KnowledgeTimeline
    revision: RevisionMetadata
    empirical_details: EmpiricalEvidenceDetails | None = None

    def __post_init__(self) -> None:
        _validate_credential_free_inert_value(self.evidence_id, field="evidence_id")
        _validate_credential_free_inert_value(self.subject_label, field="subject_label")
        if not isinstance(self.provider, ProviderCandidate):
            raise TypeError("provider must be a ProviderCandidate")
        if not isinstance(self.materiality, ReplayMateriality):
            raise TypeError("materiality must be a ReplayMateriality")
        for value, field in (
            (self.state, "state"),
            (self.provenance_state, "provenance_state"),
            (self.entitlement_state, "entitlement_state"),
        ):
            if not isinstance(value, ProviderEvidenceState):
                raise TypeError(f"{field} must be a ProviderEvidenceState")
        if not isinstance(self.origin, ProviderEvidenceOrigin):
            raise TypeError("origin must be a ProviderEvidenceOrigin")
        if not isinstance(self.knowledge, KnowledgeTimeline):
            raise TypeError("knowledge must be a KnowledgeTimeline")
        if not isinstance(self.revision, RevisionMetadata):
            raise TypeError("revision must be a RevisionMetadata")
        _validate_credential_free_revision_metadata(self.revision)
        if self.empirical_details is not None and not isinstance(
            self.empirical_details, EmpiricalEvidenceDetails
        ):
            raise TypeError("empirical_details must be an EmpiricalEvidenceDetails or None")
        if (
            self.origin is ProviderEvidenceOrigin.SOURCED_EMPIRICAL
            and self.empirical_details is None
        ):
            raise ValueError("sourced empirical evidence requires empirical_details")
        if (
            self.origin is not ProviderEvidenceOrigin.SOURCED_EMPIRICAL
            and self.empirical_details is not None
        ):
            raise ValueError("only sourced empirical evidence may carry empirical_details")
        _validate_revision_causality(self.knowledge, self.revision)
        if self.empirical_details is not None:
            if self.empirical_details.observed_at < self.knowledge.availability.source_available_at:
                raise ValueError("observed_at must not be before source_available_at")
            if self.empirical_details.observed_at > self.knowledge.recorded_at:
                raise ValueError("observed_at must be no later than recorded_at")

    def is_visible_at(self, query: ProviderReplayQuery) -> bool:
        """Return only the five-cutoff knowledge condition, separate from evidence status."""
        if not isinstance(query, ProviderReplayQuery):
            raise TypeError("query must be a ProviderReplayQuery")
        return query.cutoffs.includes(self.knowledge, self.revision)

    def is_contract_valid_at(self, query: ProviderReplayQuery) -> bool:
        """Local replay validity may exercise a synthetic or documentation record."""
        return (
            self.is_visible_at(query)
            and self.state is ProviderEvidenceState.SUPPORTED
            and self.provenance_state is ProviderEvidenceState.SUPPORTED
            and self.entitlement_state is ProviderEvidenceState.SUPPORTED
        )

    def has_complete_empirical_evidence_at(self, query: ProviderReplayQuery) -> bool:
        """Check structural sourced-evidence completeness, not an empirical replay test result."""
        return (
            self.origin is ProviderEvidenceOrigin.SOURCED_EMPIRICAL
            and self.empirical_details is not None
            and self.is_contract_valid_at(query)
        )


@dataclass(frozen=True, slots=True)
class ProviderReplayDecision:
    """Derived local-contract and empirical outcomes for one replay record."""

    evidence: ProviderReplayEvidence
    query: ProviderReplayQuery
    bakeoff: ProviderBakeoff

    def __post_init__(self) -> None:
        if not isinstance(self.evidence, ProviderReplayEvidence):
            raise TypeError("evidence must be a ProviderReplayEvidence")
        if not isinstance(self.query, ProviderReplayQuery):
            raise TypeError("query must be a ProviderReplayQuery")
        if not isinstance(self.bakeoff, ProviderBakeoff):
            raise TypeError("bakeoff must be a ProviderBakeoff")

    @property
    def provider_evaluation(self) -> ProviderEvaluation:
        return self.bakeoff.evaluation_for(self.evidence.provider)

    @property
    def provider_blocked_capabilities(self) -> tuple[ProviderCapability, ...]:
        return self.provider_evaluation.blocked_capabilities_at(self.query)

    @property
    def contract_exclusions(self) -> tuple[ProviderReplayExclusion, ...]:
        exclusions: list[ProviderReplayExclusion] = []
        if not self.evidence.is_visible_at(self.query):
            exclusions.append(ProviderReplayExclusion.AFTER_KNOWLEDGE_CUTOFF)
        for state, unknown, unavailable in (
            (
                self.evidence.state,
                ProviderReplayExclusion.EVIDENCE_UNKNOWN,
                ProviderReplayExclusion.EVIDENCE_UNAVAILABLE,
            ),
            (
                self.evidence.provenance_state,
                ProviderReplayExclusion.PROVENANCE_UNKNOWN,
                ProviderReplayExclusion.PROVENANCE_UNAVAILABLE,
            ),
            (
                self.evidence.entitlement_state,
                ProviderReplayExclusion.ENTITLEMENT_UNKNOWN,
                ProviderReplayExclusion.ENTITLEMENT_UNAVAILABLE,
            ),
        ):
            if reason := _state_exclusion(state, unknown=unknown, unavailable=unavailable):
                exclusions.append(reason)
        if self.provider_blocked_capabilities:
            exclusions.append(ProviderReplayExclusion.PROVIDER_CONTRACT_BLOCKED)
        return tuple(exclusions)

    @property
    def empirical_evidence_exclusions(self) -> tuple[ProviderReplayExclusion, ...]:
        exclusions: list[ProviderReplayExclusion] = []
        if not self.evidence.has_complete_empirical_evidence_at(self.query):
            exclusions.append(ProviderReplayExclusion.REPLAY_RECORD_EMPIRICAL_EVIDENCE_INCOMPLETE)
        if not self.provider_evaluation.has_complete_empirical_evidence_at(self.query):
            exclusions.append(ProviderReplayExclusion.PROVIDER_EMPIRICAL_EVIDENCE_INCOMPLETE)
        return tuple(exclusions)

    @property
    def contract_included(self) -> bool:
        return not self.contract_exclusions

    @property
    def empirical_evidence_complete(self) -> bool:
        """Report complete sourced-evidence metadata without claiming a replay test occurred."""
        return self.contract_included and not self.empirical_evidence_exclusions

    @property
    def production_usable(self) -> bool:
        """Fail closed while REQ-PROVIDER-006 source-specific authorization is deferred."""
        return False


@dataclass(frozen=True, slots=True)
class ProviderReplayResult:
    """Complete deterministic result; local contract inclusion is never a production-use claim."""

    bakeoff: ProviderBakeoff
    query: ProviderReplayQuery
    records: tuple[ProviderReplayEvidence, ...]
    decisions: tuple[ProviderReplayDecision, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.bakeoff, ProviderBakeoff):
            raise TypeError("bakeoff must be a ProviderBakeoff")
        if not isinstance(self.query, ProviderReplayQuery):
            raise TypeError("query must be a ProviderReplayQuery")
        if not isinstance(self.records, tuple) or not all(
            isinstance(record, ProviderReplayEvidence) for record in self.records
        ):
            raise TypeError("records must contain only ProviderReplayEvidence values")
        record_ids = tuple(record.evidence_id for record in self.records)
        if len(record_ids) != len(set(record_ids)):
            raise ValueError("records must not repeat an evidence_id")
        if not isinstance(self.decisions, tuple) or not all(
            isinstance(decision, ProviderReplayDecision) for decision in self.decisions
        ):
            raise TypeError("decisions must contain only ProviderReplayDecision values")
        if len(self.decisions) != len(self.records):
            raise ValueError("decisions must contain exactly one entry per declared replay record")
        if any(
            decision.evidence is not record
            for record, decision in zip(self.records, self.decisions, strict=True)
        ):
            raise ValueError("decisions must retain declared replay record identities in order")
        if any(decision.query != self.query for decision in self.decisions):
            raise ValueError("decisions must use the result replay query")
        if any(decision.bakeoff is not self.bakeoff for decision in self.decisions):
            raise ValueError("decisions must retain the result canonical bakeoff")

    @property
    def contract_included(self) -> tuple[ProviderReplayDecision, ...]:
        return tuple(decision for decision in self.decisions if decision.contract_included)

    @property
    def contract_excluded(self) -> tuple[ProviderReplayDecision, ...]:
        return tuple(decision for decision in self.decisions if not decision.contract_included)


def _state_exclusion(
    state: ProviderEvidenceState,
    *,
    unknown: ProviderReplayExclusion,
    unavailable: ProviderReplayExclusion,
) -> ProviderReplayExclusion | None:
    if state is ProviderEvidenceState.SUPPORTED:
        return None
    if state is ProviderEvidenceState.UNKNOWN:
        return unknown
    return unavailable


def _validate_revision_causality(
    knowledge: KnowledgeTimeline,
    revision: RevisionMetadata,
) -> None:
    """Reject evidence whose source, revision, and recording knowledge conflict."""
    if revision.revision_available_at < knowledge.availability.source_available_at:
        raise ValueError("revision_available_at must not be before source_available_at")
    if revision.revision_available_at > knowledge.recorded_at:
        raise ValueError("revision_available_at must not be after recorded_at")


def replay_provider_evidence(
    bakeoff: ProviderBakeoff,
    records: tuple[ProviderReplayEvidence, ...],
    query: ProviderReplayQuery,
) -> ProviderReplayResult:
    """Evaluate metadata locally, with no provider activation, external I/O, or source payload."""
    if not isinstance(bakeoff, ProviderBakeoff):
        raise TypeError("bakeoff must be a ProviderBakeoff")
    if not isinstance(records, tuple) or not all(
        isinstance(record, ProviderReplayEvidence) for record in records
    ):
        raise TypeError("records must contain only ProviderReplayEvidence values")
    if not isinstance(query, ProviderReplayQuery):
        raise TypeError("query must be a ProviderReplayQuery")
    evidence_ids = tuple(record.evidence_id for record in records)
    if len(evidence_ids) != len(set(evidence_ids)):
        raise ValueError("records must not repeat an evidence_id")
    decisions = tuple(ProviderReplayDecision(record, query, bakeoff) for record in records)
    return ProviderReplayResult(bakeoff, query, records, decisions)
