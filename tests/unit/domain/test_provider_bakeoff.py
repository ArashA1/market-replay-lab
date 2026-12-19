"""Unit coverage for fail-closed, local-only provider evaluation and replay contracts."""

from __future__ import annotations

from base64 import b64encode, urlsafe_b64encode
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from ai_trading_lab.domain.data import (
    Availability,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    RevisionKind,
    RevisionMetadata,
)
from ai_trading_lab.domain.identifiers import VersionRef
from ai_trading_lab.domain.provider_bakeoff import (
    EmpiricalEvidenceDetails,
    ProviderBakeoff,
    ProviderCandidate,
    ProviderCapability,
    ProviderCapabilityEvidence,
    ProviderEvaluation,
    ProviderEvidenceOrigin,
    ProviderEvidenceState,
    ProviderReplayEvidence,
    ProviderReplayExclusion,
    ProviderReplayQuery,
    ProviderReplayResult,
    ReplayMateriality,
    replay_provider_evidence,
)
from ai_trading_lab.domain.temporal import TimestampQuality, UtcTimestamp


def _time(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 7, 29, hour, tzinfo=UTC))


def _timeline(hour: int) -> KnowledgeTimeline:
    return KnowledgeTimeline(
        Availability(_time(hour), TimestampQuality.KNOWN, _time(hour + 1)),
        _time(hour + 2),
        _time(hour + 3),
    )


def _revision(label: str, hour: int) -> RevisionMetadata:
    return RevisionMetadata(RevisionKind.ORIGINAL, VersionRef(label), None, _time(hour))


def _query(hour: int = 12) -> ProviderReplayQuery:
    cutoff = _time(hour)
    return ProviderReplayQuery(
        cutoff,
        KnowledgeCutoffs(cutoff, cutoff, cutoff, cutoff, cutoff),
    )


def _empirical_details(hour: int = 1) -> EmpiricalEvidenceDetails:
    return EmpiricalEvidenceDetails(
        "retained-source-reference",
        "retained-entitlement-basis",
        _time(hour),
    )


def _base64_text(value: str) -> str:
    return b64encode(value.encode("utf-8")).decode("ascii")


def _base64url_text(value: str) -> str:
    return urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")


def _construct_metadata_with_screened_field(field: str, credential_text: str) -> object:
    details = _empirical_details(1)
    if field == "provenance_reference":
        return EmpiricalEvidenceDetails(
            f"https://example.invalid/evidence?record={credential_text}",
            "retained-entitlement-basis",
            _time(1),
        )
    if field == "entitlement_basis":
        return EmpiricalEvidenceDetails(
            "retained-source-reference",
            f"retained-basis:{credential_text}",
            _time(1),
        )
    if field == "evidence_label":
        return ProviderCapabilityEvidence(
            ProviderCandidate.ALPACA_FREE,
            ProviderCapability.COVERAGE,
            ProviderEvidenceState.SUPPORTED,
            ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
            f"safe:{credential_text}",
            _timeline(1),
            _revision("safe-capability-v1", 1),
            details,
        )
    if field in {"evidence_id", "subject_label"}:
        return ProviderReplayEvidence(
            f"safe:{credential_text}" if field == "evidence_id" else "safe-replay-evidence",
            f"safe {credential_text}" if field == "subject_label" else "safe replay subject",
            ProviderCandidate.FMP_BASIC,
            ReplayMateriality.MATERIAL,
            ProviderEvidenceState.SUPPORTED,
            ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
            ProviderEvidenceState.SUPPORTED,
            ProviderEvidenceState.SUPPORTED,
            _timeline(1),
            _revision("safe-replay-v1", 1),
            details,
        )
    if field == "revision.version_id":
        revision = RevisionMetadata(
            RevisionKind.ORIGINAL,
            VersionRef(credential_text),
            None,
            _time(1),
        )
    elif field == "revision.predecessor_version_id":
        revision = RevisionMetadata(
            RevisionKind.CORRECTION,
            VersionRef("safe-revision-v2"),
            VersionRef(credential_text),
            _time(1),
        )
    else:
        raise ValueError(f"unsupported screened field: {field}")
    return ProviderCapabilityEvidence(
        ProviderCandidate.ALPACA_FREE,
        ProviderCapability.COVERAGE,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
        "safe-capability-evidence",
        _timeline(1),
        revision,
        details,
    )


def _capability(
    provider: ProviderCandidate,
    capability: ProviderCapability,
    *,
    state: ProviderEvidenceState = ProviderEvidenceState.SUPPORTED,
    origin: ProviderEvidenceOrigin = ProviderEvidenceOrigin.LOCAL_SYNTHETIC_REPLAY,
    hour: int = 1,
) -> ProviderCapabilityEvidence:
    details = (
        _empirical_details(hour) if origin is ProviderEvidenceOrigin.SOURCED_EMPIRICAL else None
    )
    return ProviderCapabilityEvidence(
        provider,
        capability,
        state,
        origin,
        f"local-{provider.value}-{capability.value}",
        _timeline(hour),
        _revision(f"{provider.value}-{capability.value}-v1", hour),
        details,
    )


def _applicability(provider: ProviderCandidate) -> tuple[ProviderCapability, ...]:
    """Synthetic role assignment for contract testing; it asserts no real provider behavior."""
    return {
        ProviderCandidate.ALPACA_FREE: (
            ProviderCapability.COVERAGE,
            ProviderCapability.POINT_IN_TIME_TIMESTAMPS,
            ProviderCapability.CORPORATE_ACTIONS,
            ProviderCapability.RATE_LIMITS,
        ),
        ProviderCandidate.FMP_BASIC: (
            ProviderCapability.ESTIMATE_HISTORY,
            ProviderCapability.NEWS_LATENCY,
        ),
        ProviderCandidate.SEC_EDGAR: (
            ProviderCapability.EARNINGS_TIMING,
            ProviderCapability.PROVENANCE,
        ),
        ProviderCandidate.ISSUER_IR: (ProviderCapability.ENTITLEMENT,),
    }[provider]


def _evaluation(
    provider: ProviderCandidate,
    *,
    state: ProviderEvidenceState = ProviderEvidenceState.SUPPORTED,
    origin: ProviderEvidenceOrigin = ProviderEvidenceOrigin.LOCAL_SYNTHETIC_REPLAY,
) -> ProviderEvaluation:
    applicable = _applicability(provider)
    return ProviderEvaluation(
        provider,
        applicable,
        tuple(
            _capability(provider, capability, state=state, origin=origin)
            for capability in applicable
        ),
    )


def _bakeoff(
    *,
    origin: ProviderEvidenceOrigin = ProviderEvidenceOrigin.LOCAL_SYNTHETIC_REPLAY,
    fmp_state: ProviderEvidenceState = ProviderEvidenceState.SUPPORTED,
) -> ProviderBakeoff:
    return ProviderBakeoff(
        tuple(
            _evaluation(
                provider,
                state=fmp_state
                if provider is ProviderCandidate.FMP_BASIC
                else ProviderEvidenceState.SUPPORTED,
                origin=origin,
            )
            for provider in ProviderCandidate
        )
    )


def _record(
    *,
    evidence_id: str = "synthetic-temporal-cutoff-regression",
    hour: int = 13,
    state: ProviderEvidenceState = ProviderEvidenceState.SUPPORTED,
    provenance_state: ProviderEvidenceState = ProviderEvidenceState.SUPPORTED,
    entitlement_state: ProviderEvidenceState = ProviderEvidenceState.SUPPORTED,
    origin: ProviderEvidenceOrigin = ProviderEvidenceOrigin.LOCAL_SYNTHETIC_REPLAY,
) -> ProviderReplayEvidence:
    details = (
        _empirical_details(hour) if origin is ProviderEvidenceOrigin.SOURCED_EMPIRICAL else None
    )
    return ProviderReplayEvidence(
        evidence_id,
        "synthetic temporal-cutoff regression",
        ProviderCandidate.FMP_BASIC,
        ReplayMateriality.MATERIAL,
        state,
        origin,
        provenance_state,
        entitlement_state,
        _timeline(hour),
        _revision(f"{evidence_id}-v1", hour),
        details,
    )


def _cutoff_query_with_one_late_field(field: str) -> ProviderReplayQuery:
    cutoffs = {
        "source_availability": _time(13),
        "local_ingestion": _time(13),
        "revision_availability": _time(13),
        "normalized_parsing": _time(13),
        "recording": _time(13),
    }
    cutoffs[field] = _time(12)
    return ProviderReplayQuery(
        _time(13),
        KnowledgeCutoffs(
            cutoffs["source_availability"],
            cutoffs["local_ingestion"],
            cutoffs["revision_availability"],
            cutoffs["normalized_parsing"],
            cutoffs["recording"],
        ),
    )


def _record_late_at_one_knowledge_field(field: str) -> ProviderReplayEvidence:
    source_hour = 13 if field == "source_availability" else 1
    ingestion_hour = 13 if field == "local_ingestion" else max(source_hour, 2)
    parsed_hour = 13 if field == "normalized_parsing" else max(ingestion_hour, 3)
    recorded_hour = 13
    revision_hour = 13
    knowledge = KnowledgeTimeline(
        Availability(_time(source_hour), TimestampQuality.KNOWN, _time(ingestion_hour)),
        _time(parsed_hour),
        _time(recorded_hour),
    )
    return ProviderReplayEvidence(
        f"late-{field}-metadata",
        "synthetic temporal-cutoff regression",
        ProviderCandidate.FMP_BASIC,
        ReplayMateriality.MATERIAL,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceOrigin.LOCAL_SYNTHETIC_REPLAY,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceState.SUPPORTED,
        knowledge,
        _revision(f"late-{field}-metadata-v1", revision_hour),
    )


def test_provider_evaluation_models_only_declared_applicable_capabilities() -> None:
    sec_evaluation = _evaluation(ProviderCandidate.SEC_EDGAR)
    issuer_evaluation = _evaluation(ProviderCandidate.ISSUER_IR)

    assert sec_evaluation.applicable_capabilities == (
        ProviderCapability.EARNINGS_TIMING,
        ProviderCapability.PROVENANCE,
    )
    assert issuer_evaluation.applicable_capabilities == (ProviderCapability.ENTITLEMENT,)

    with pytest.raises(ValueError, match="exactly match applicable_capabilities"):
        ProviderEvaluation(
            ProviderCandidate.SEC_EDGAR,
            (ProviderCapability.EARNINGS_TIMING,),
            (
                _capability(ProviderCandidate.SEC_EDGAR, ProviderCapability.EARNINGS_TIMING),
                _capability(ProviderCandidate.SEC_EDGAR, ProviderCapability.ESTIMATE_HISTORY),
            ),
        )


def test_composite_stack_covers_required_roles_across_all_four_labels() -> None:
    bakeoff = _bakeoff(origin=ProviderEvidenceOrigin.SOURCED_EMPIRICAL)
    provider_outcomes = bakeoff.provider_outcomes_at(_query())
    composite = bakeoff.composite_outcome_at(_query())
    decision = replay_provider_evidence(
        bakeoff,
        (_record(hour=1, origin=ProviderEvidenceOrigin.SOURCED_EMPIRICAL),),
        _query(),
    ).decisions[0]

    assert tuple(outcome.provider for outcome in provider_outcomes) == tuple(ProviderCandidate)
    assert composite.uncovered_capabilities == ()
    assert composite.contract_blocked_capabilities == ()
    assert composite.empirical_evidence_incomplete_capabilities == ()
    assert composite.contract_eligible is True
    assert all(outcome.empirical_evidence_complete for outcome in provider_outcomes)
    assert composite.empirical_evidence_complete is True
    assert decision.empirical_evidence_complete is True
    assert all(outcome.production_usable is False for outcome in provider_outcomes)
    assert composite.production_usable is False
    assert decision.production_usable is False


def test_local_synthetic_evidence_can_exercise_contract_but_never_production_eligibility() -> None:
    bakeoff = _bakeoff()
    provider_outcomes = bakeoff.provider_outcomes_at(_query())
    composite = bakeoff.composite_outcome_at(_query())
    record = _record(hour=1)
    decision = replay_provider_evidence(bakeoff, (record,), _query()).decisions[0]

    assert all(outcome.contract_valid for outcome in provider_outcomes)
    assert all(outcome.empirical_evidence_complete is False for outcome in provider_outcomes)
    assert all(outcome.production_usable is False for outcome in provider_outcomes)
    assert composite.contract_eligible is True
    assert composite.empirical_evidence_complete is False
    assert composite.production_usable is False
    assert decision.contract_included is True
    assert decision.empirical_evidence_complete is False
    assert decision.production_usable is False
    assert decision.empirical_evidence_exclusions == (
        ProviderReplayExclusion.REPLAY_RECORD_EMPIRICAL_EVIDENCE_INCOMPLETE,
        ProviderReplayExclusion.PROVIDER_EMPIRICAL_EVIDENCE_INCOMPLETE,
    )


@pytest.mark.parametrize(
    ("constructor", "expected_error"),
    [
        (
            lambda: ProviderCapabilityEvidence(
                ProviderCandidate.ALPACA_FREE,
                ProviderCapability.COVERAGE,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
                "missing-empirical-details",
                _timeline(1),
                _revision("missing-empirical-details-v1", 1),
            ),
            "sourced empirical evidence requires empirical_details",
        ),
        (
            lambda: ProviderReplayEvidence(
                "missing-empirical-replay-details",
                "synthetic temporal-cutoff regression",
                ProviderCandidate.FMP_BASIC,
                ReplayMateriality.MATERIAL,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceState.SUPPORTED,
                _timeline(1),
                _revision("missing-empirical-replay-details-v1", 1),
            ),
            "sourced empirical evidence requires empirical_details",
        ),
    ],
)
def test_sourced_empirical_records_require_provenance_entitlement_and_observation_metadata(
    constructor: Callable[[], object],
    expected_error: str,
) -> None:
    with pytest.raises(ValueError, match=expected_error):
        constructor()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        pytest.param(
            "provenance_reference",
            "https://example.invalid/evidence?bearer=opaque",
            id="provenance-bearer-parameter",
        ),
        pytest.param(
            "provenance_reference",
            "https://example.invalid/evidence?api-token=opaque",
            id="provenance-api-token-parameter",
        ),
        pytest.param(
            "provenance_reference",
            "https://example.invalid/evidence?session_id=opaque",
            id="provenance-session-parameter",
        ),
        pytest.param(
            "provenance_reference",
            "https://example.invalid/evidence?cookie=opaque",
            id="provenance-cookie-parameter",
        ),
        pytest.param(
            "provenance_reference",
            "https://example.invalid/evidence?JWT=opaque",
            id="provenance-jwt-parameter",
        ),
        pytest.param(
            "provenance_reference",
            "https://example.invalid/evidence?OAuth=opaque",
            id="provenance-oauth-parameter",
        ),
        pytest.param(
            "provenance_reference",
            "https://example.invalid/evidence?password=opaque",
            id="provenance-password-parameter",
        ),
        pytest.param(
            "provenance_reference",
            "https://example.invalid/evidence?key=opaque",
            id="provenance-key-parameter",
        ),
        pytest.param(
            "provenance_reference",
            "https://example.invalid/evidence?credential=opaque",
            id="provenance-credential-parameter",
        ),
        pytest.param(
            "provenance_reference",
            "https://example.invalid/evidence?reference=Bearer%2520opaque",
            id="provenance-encoded-bearer-value",
        ),
        pytest.param(
            "provenance_reference",
            "https://example.invalid/evidence?reference=eyJabc.def.ghi",
            id="provenance-compact-jwt-value",
        ),
        pytest.param("entitlement_basis", "bearer:opaque", id="entitlement-bearer"),
        pytest.param("entitlement_basis", "api-token:opaque", id="entitlement-api-token"),
        pytest.param("entitlement_basis", "session-id:opaque", id="entitlement-session"),
        pytest.param("entitlement_basis", "cookie:opaque", id="entitlement-cookie"),
        pytest.param("entitlement_basis", "JWT:opaque", id="entitlement-jwt"),
        pytest.param("entitlement_basis", "OAuth:opaque", id="entitlement-oauth"),
        pytest.param("entitlement_basis", "password:opaque", id="entitlement-password"),
        pytest.param("entitlement_basis", "key:opaque", id="entitlement-key"),
        pytest.param("entitlement_basis", "credential:opaque", id="entitlement-credential"),
        pytest.param(
            "entitlement_basis",
            "api%252Dtoken:opaque",
            id="entitlement-encoded-api-token",
        ),
        pytest.param(
            "entitlement_basis",
            "retained-reference:eyJabc.def.ghi",
            id="entitlement-compact-jwt-value",
        ),
    ],
)
def test_empirical_details_reject_credential_forms_in_direct_provenance_and_entitlement_input(
    field: str,
    value: str,
) -> None:
    """Credential semantics cannot enter either metadata field through a direct constructor."""
    provenance_reference = value if field == "provenance_reference" else "public-evidence-record"
    entitlement_basis = value if field == "entitlement_basis" else "project-use:terms-v1"

    with pytest.raises(ValueError):
        EmpiricalEvidenceDetails(provenance_reference, entitlement_basis, _time(1))


def test_empirical_details_accepts_safe_inert_identifiers() -> None:
    details = EmpiricalEvidenceDetails(
        "https://example.invalid/evidence?record=2026-07-29#public-reference",
        "project-use:terms-v1",
        _time(1),
    )

    assert details.provenance_reference.endswith("#public-reference")
    assert details.entitlement_basis == "project-use:terms-v1"


@pytest.mark.parametrize(
    "credential_text",
    (
        "sk_live_opaque",
        "sk%255Flive%255Fopaque",
        "skliveopaque",
        "bearertokenopaque",
        "session%252Did=opaque",
        "cookie=opaque",
        "JWT:opaque",
        "OAuthTokenOpaque",
        "password=opaque",
        "api%252Dkey=opaque",
        "credential=opaque",
    ),
)
def test_capability_evidence_rejects_secret_like_label_before_empirical_outcome(
    credential_text: str,
) -> None:
    """Direct construction rejects secret-like labels before empirical completeness is evaluated."""
    with pytest.raises(
        ValueError, match="evidence_label must not contain credential-bearing material"
    ):
        ProviderCapabilityEvidence(
            ProviderCandidate.ALPACA_FREE,
            ProviderCapability.COVERAGE,
            ProviderEvidenceState.SUPPORTED,
            ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
            credential_text,
            _timeline(1),
            _revision("credential-label-v1", 1),
        )


@pytest.mark.parametrize(
    ("field", "credential_text"),
    (
        ("evidence_id", "sk_live_opaque"),
        ("evidence_id", "bearertokenopaque"),
        ("evidence_id", "session%252Did=opaque"),
        ("evidence_id", "cookie=opaque"),
        ("evidence_id", "JWT:opaque"),
        ("subject_label", "OAuthTokenOpaque"),
        ("subject_label", "password=opaque"),
        ("subject_label", "api%252Dkey=opaque"),
        ("subject_label", "credential=opaque"),
    ),
)
def test_replay_evidence_rejects_secret_like_text_before_empirical_outcome(
    field: str,
    credential_text: str,
) -> None:
    """Replay IDs and labels reject direct credential text before structural outcomes exist."""
    evidence_id = credential_text if field == "evidence_id" else "safe-local-metadata"
    subject_label = (
        credential_text if field == "subject_label" else "synthetic temporal-cutoff regression"
    )

    with pytest.raises(ValueError, match=f"{field} must not contain credential-bearing material"):
        ProviderReplayEvidence(
            evidence_id,
            subject_label,
            ProviderCandidate.FMP_BASIC,
            ReplayMateriality.MATERIAL,
            ProviderEvidenceState.SUPPORTED,
            ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
            ProviderEvidenceState.SUPPORTED,
            ProviderEvidenceState.SUPPORTED,
            _timeline(1),
            _revision("credential-replay-v1", 1),
        )


_GITHUB_CREDENTIAL_VALUES = tuple(
    (f"github-{prefix}", f"{prefix}_" + "a" * 36) for prefix in ("gho", "ghp", "ghr", "ghs", "ghu")
)
_OPENAI_PROJECT_KEY = "sk-proj-" + "a" * 48
_COMMON_CREDENTIAL_VALUES = (
    ("aws-access-key-id", "AKIA" + "Z" * 16),
    *_GITHUB_CREDENTIAL_VALUES,
    ("github-fine-grained-pat", "github_pat_" + "a" * 82),
    ("slack-token", "xoxb-1234567890-abcdefghij"),
    ("google-api-key", "AIza" + "A" * 35),
)
_CREDENTIAL_SCREENED_FIELDS = (
    "provenance_reference",
    "entitlement_basis",
    "evidence_label",
    "evidence_id",
    "subject_label",
    "revision.version_id",
    "revision.predecessor_version_id",
)
_ENCODED_CREDENTIAL_VALUES = (
    ("base64-token", "dG9rZW46b3BhcXVl"),
    ("base64url-token", "dG9rZW46b3BhcXVl77-_"),
    (
        "wrapped-base64url-control-prefixed-github-pat",
        "a" * 17 + _base64url_text("\x00ghp_" + "a" * 36) + "b" * 17,
    ),
    *tuple(
        (
            f"nested-base64-{credential_kind}",
            _base64_text(_base64_text(credential_text)),
        )
        for credential_kind, credential_text in _GITHUB_CREDENTIAL_VALUES
    ),
)
_WRAPPED_BASE64_CREDENTIAL_VALUES = (
    ("base64", _base64_text("token:opaque")),
    ("base64url", _base64url_text("token:opaque\uffff")),
)
_SIGNATURE_MARKER_CREDENTIAL_VALUES = (
    ("direct-sig-marker", "sig-opaque"),
    ("base64-sig-marker", _base64_text("sig=opaque")),
    ("base64url-sig-marker", _base64url_text("sig=opaque")),
)


@pytest.mark.parametrize(
    ("field", "credential_text"),
    tuple(
        pytest.param(field, credential_text, id=f"{field}-{credential_kind}")
        for field in (
            "provenance_reference",
            "entitlement_basis",
            "evidence_label",
            "evidence_id",
            "subject_label",
        )
        for credential_kind, credential_text in _COMMON_CREDENTIAL_VALUES
    ),
)
def test_provider_metadata_rejects_common_credential_values_in_all_direct_fields(
    field: str,
    credential_text: str,
) -> None:
    """Every M6 text metadata field rejects common credential-shaped values."""
    details = _empirical_details(1)
    with pytest.raises(ValueError, match=f"{field} must not contain credential-bearing material"):
        if field == "provenance_reference":
            EmpiricalEvidenceDetails(
                f"https://example.invalid/evidence?record={credential_text}",
                "retained-entitlement-basis",
                _time(1),
            )
        elif field == "entitlement_basis":
            EmpiricalEvidenceDetails(
                "retained-source-reference",
                f"retained-basis:{credential_text}",
                _time(1),
            )
        elif field == "evidence_label":
            ProviderCapabilityEvidence(
                ProviderCandidate.ALPACA_FREE,
                ProviderCapability.COVERAGE,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
                credential_text,
                _timeline(1),
                _revision("structurally-complete-capability-v1", 1),
                details,
            )
        else:
            ProviderReplayEvidence(
                credential_text if field == "evidence_id" else "safe-replay-evidence",
                credential_text if field == "subject_label" else "safe synthetic replay",
                ProviderCandidate.FMP_BASIC,
                ReplayMateriality.MATERIAL,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceState.SUPPORTED,
                _timeline(1),
                _revision("structurally-complete-replay-v1", 1),
                details,
            )


@pytest.mark.parametrize("field", _CREDENTIAL_SCREENED_FIELDS)
def test_provider_metadata_rejects_long_openai_project_key_in_all_screened_fields(
    field: str,
) -> None:
    """Every shared M6 text path rejects a long OpenAI project-key shape."""
    with pytest.raises(ValueError, match=f"{field} must not contain credential-bearing material"):
        _construct_metadata_with_screened_field(field, _OPENAI_PROJECT_KEY)


@pytest.mark.parametrize(
    ("credential_kind", "credential_text"),
    _ENCODED_CREDENTIAL_VALUES,
)
@pytest.mark.parametrize("field", _CREDENTIAL_SCREENED_FIELDS)
def test_provider_metadata_rejects_canonical_encoded_credential_text_in_all_screened_fields(
    field: str,
    credential_kind: str,
    credential_text: str,
) -> None:
    """Every M6 text field screens bounded Base64 and Base64url layers for credentials."""
    with pytest.raises(ValueError, match=f"{field} must not contain credential-bearing material"):
        _construct_metadata_with_screened_field(field, credential_text)


@pytest.mark.parametrize(
    ("encoding", "credential_text"),
    _WRAPPED_BASE64_CREDENTIAL_VALUES,
)
@pytest.mark.parametrize("field", _CREDENTIAL_SCREENED_FIELDS)
def test_provider_metadata_rejects_canonical_base64_credential_with_seventeen_character_wrappers(
    field: str,
    encoding: str,
    credential_text: str,
) -> None:
    """Every bounded M6 metadata path detects arbitrary-length alphanumeric wrappers."""
    wrapped_credential = "a" * 17 + credential_text + "b" * 17
    with pytest.raises(ValueError, match=f"{field} must not contain credential-bearing material"):
        _construct_metadata_with_screened_field(field, wrapped_credential)


@pytest.mark.parametrize("field", _CREDENTIAL_SCREENED_FIELDS)
def test_provider_metadata_rejects_oversized_text_before_credential_scan(field: str) -> None:
    with pytest.raises(ValueError, match=f"{field} must not exceed 512 characters"):
        _construct_metadata_with_screened_field(field, "a" * 513)


@pytest.mark.parametrize("field", _CREDENTIAL_SCREENED_FIELDS)
def test_provider_metadata_accepts_alphanumeric_wrapped_nonsecret_base64_text(field: str) -> None:
    wrapped_nonsecret = "x" + _base64_text("public-evidence") + "x"

    assert _construct_metadata_with_screened_field(field, wrapped_nonsecret) is not None


@pytest.mark.parametrize(
    ("credential_kind", "credential_text"),
    _SIGNATURE_MARKER_CREDENTIAL_VALUES,
)
@pytest.mark.parametrize("field", _CREDENTIAL_SCREENED_FIELDS)
def test_provider_metadata_rejects_signature_markers_in_all_screened_fields(
    field: str,
    credential_kind: str,
    credential_text: str,
) -> None:
    """Every M6 text field rejects direct and canonical encoded signature markers."""
    with pytest.raises(ValueError, match=f"{field} must not contain credential-bearing material"):
        _construct_metadata_with_screened_field(field, credential_text)


@pytest.mark.parametrize("field", _CREDENTIAL_SCREENED_FIELDS)
def test_provider_metadata_accepts_ordinary_identifiers_with_a_sig_prefix(field: str) -> None:
    """A token-boundary signature check leaves ordinary signal identifiers usable."""
    assert _construct_metadata_with_screened_field(field, "signal-quality-v1") is not None


def test_provider_metadata_accepts_canonical_base64_text_that_decodes_to_nonsecret_metadata() -> (
    None
):
    nonsecret_label = _base64_text("public evidence label")
    nonsecret_identifier = _base64_text("public-entitlement")
    details = EmpiricalEvidenceDetails(
        f"https://example.invalid/evidence?record={nonsecret_label}",
        nonsecret_identifier,
        _time(1),
    )
    capability = ProviderCapabilityEvidence(
        ProviderCandidate.ALPACA_FREE,
        ProviderCapability.COVERAGE,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
        nonsecret_label,
        _timeline(1),
        _revision(nonsecret_identifier, 1),
        details,
    )

    assert capability.evidence_label == nonsecret_label
    assert capability.revision.version_id.value == nonsecret_identifier


def _revision_with_encoded_github_pat(field: str) -> RevisionMetadata:
    encoded_pat = "ghp%255F" + "a" * 36
    if field == "version_id":
        return RevisionMetadata(
            RevisionKind.ORIGINAL,
            VersionRef(encoded_pat),
            None,
            _time(1),
        )
    return RevisionMetadata(
        RevisionKind.CORRECTION,
        VersionRef("ordinary-provider-evidence-v2"),
        VersionRef(encoded_pat),
        _time(1),
    )


@pytest.mark.parametrize("evidence_kind", ("capability", "replay"))
@pytest.mark.parametrize("revision_field", ("version_id", "predecessor_version_id"))
def test_provider_evidence_rejects_encoded_nested_revision_credential_before_outcome(
    evidence_kind: str,
    revision_field: str,
) -> None:
    """Nested current and predecessor version references cannot carry encoded credentials."""
    revision = _revision_with_encoded_github_pat(revision_field)
    details = _empirical_details(1)

    with pytest.raises(
        ValueError,
        match=f"revision.{revision_field} must not contain credential-bearing material",
    ):
        if evidence_kind == "capability":
            ProviderCapabilityEvidence(
                ProviderCandidate.ALPACA_FREE,
                ProviderCapability.COVERAGE,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
                "structurally-complete-capability-evidence",
                _timeline(1),
                revision,
                details,
            )
        else:
            ProviderReplayEvidence(
                "structurally-complete-replay-evidence",
                "safe synthetic replay",
                ProviderCandidate.FMP_BASIC,
                ReplayMateriality.MATERIAL,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceState.SUPPORTED,
                _timeline(1),
                revision,
                details,
            )


def test_provider_evidence_accepts_ordinary_current_and_predecessor_revision_ids() -> None:
    revision = RevisionMetadata(
        RevisionKind.CORRECTION,
        VersionRef("ordinary-provider-evidence-v2"),
        VersionRef("ordinary-provider-evidence-v1"),
        _time(1),
    )
    details = _empirical_details(1)
    capability = ProviderCapabilityEvidence(
        ProviderCandidate.ALPACA_FREE,
        ProviderCapability.COVERAGE,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
        "structurally-complete-capability-evidence",
        _timeline(1),
        revision,
        details,
    )
    replay = ProviderReplayEvidence(
        "structurally-complete-replay-evidence",
        "safe synthetic replay",
        ProviderCandidate.FMP_BASIC,
        ReplayMateriality.MATERIAL,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceState.SUPPORTED,
        _timeline(1),
        revision,
        details,
    )

    assert capability.revision == revision
    assert replay.revision == revision


def test_provider_evidence_accepts_ordinary_local_identifiers_and_synthetic_subject_label() -> None:
    capability = ProviderCapabilityEvidence(
        ProviderCandidate.ALPACA_FREE,
        ProviderCapability.COVERAGE,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceOrigin.LOCAL_SYNTHETIC_REPLAY,
        "local-provider-evidence-v1",
        _timeline(1),
        _revision("local-provider-evidence-v1", 1),
    )
    replay = ProviderReplayEvidence(
        "synthetic-temporal-cutoff-regression",
        "synthetic temporal-cutoff regression",
        ProviderCandidate.FMP_BASIC,
        ReplayMateriality.MATERIAL,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceOrigin.LOCAL_SYNTHETIC_REPLAY,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceState.SUPPORTED,
        _timeline(1),
        _revision("synthetic-temporal-cutoff-regression-v1", 1),
    )

    assert capability.evidence_label == "local-provider-evidence-v1"
    assert replay.evidence_id == "synthetic-temporal-cutoff-regression"
    assert replay.subject_label == "synthetic temporal-cutoff regression"


@pytest.mark.parametrize(
    ("constructor", "expected_error"),
    [
        pytest.param(
            lambda: ProviderCapabilityEvidence(
                ProviderCandidate.ALPACA_FREE,
                ProviderCapability.COVERAGE,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
                "pre-source-capability-observation",
                _timeline(1),
                _revision("pre-source-capability-observation-v1", 1),
                EmpiricalEvidenceDetails(
                    "retained-source-reference",
                    "retained-entitlement-basis",
                    _time(0),
                ),
            ),
            "observed_at must not be before source_available_at",
            id="capability",
        ),
        pytest.param(
            lambda: ProviderReplayEvidence(
                "pre-source-replay-observation",
                "synthetic temporal-cutoff regression",
                ProviderCandidate.FMP_BASIC,
                ReplayMateriality.MATERIAL,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceState.SUPPORTED,
                _timeline(1),
                _revision("pre-source-replay-observation-v1", 1),
                EmpiricalEvidenceDetails(
                    "retained-source-reference",
                    "retained-entitlement-basis",
                    _time(0),
                ),
            ),
            "observed_at must not be before source_available_at",
            id="replay",
        ),
    ],
)
def test_pre_source_empirical_observation_cannot_construct_provider_or_replay_evidence(
    constructor: Callable[[], object],
    expected_error: str,
) -> None:
    """Pre-availability observation time fails before it can yield production eligibility."""
    with pytest.raises(ValueError, match=expected_error):
        constructor()


@pytest.mark.parametrize(
    "constructor",
    [
        pytest.param(
            lambda: ProviderCapabilityEvidence(
                ProviderCandidate.ALPACA_FREE,
                ProviderCapability.COVERAGE,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
                "post-recorded-capability-observation",
                _timeline(1),
                _revision("post-recorded-capability-observation-v1", 1),
                EmpiricalEvidenceDetails(
                    "retained-source-reference",
                    "retained-entitlement-basis",
                    _time(5),
                ),
            ),
            id="capability",
        ),
        pytest.param(
            lambda: ProviderReplayEvidence(
                "post-recorded-replay-observation",
                "synthetic temporal-cutoff regression",
                ProviderCandidate.FMP_BASIC,
                ReplayMateriality.MATERIAL,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
                ProviderEvidenceState.SUPPORTED,
                ProviderEvidenceState.SUPPORTED,
                _timeline(1),
                _revision("post-recorded-replay-observation-v1", 1),
                EmpiricalEvidenceDetails(
                    "retained-source-reference",
                    "retained-entitlement-basis",
                    _time(5),
                ),
            ),
            id="replay",
        ),
    ],
)
def test_post_recorded_empirical_observation_cannot_construct_provider_or_replay_evidence(
    constructor: Callable[[], object],
) -> None:
    with pytest.raises(ValueError, match="observed_at must be no later than recorded_at"):
        constructor()


@pytest.mark.parametrize(
    "field",
    (
        "source_availability",
        "local_ingestion",
        "revision_availability",
        "normalized_parsing",
        "recording",
    ),
)
def test_each_knowledge_cutoff_independently_excludes_late_metadata(field: str) -> None:
    record = _record_late_at_one_knowledge_field(field)
    query = _cutoff_query_with_one_late_field(field)

    decision = replay_provider_evidence(_bakeoff(), (record,), query).decisions[0]

    assert decision.contract_included is False
    assert decision.contract_exclusions == (ProviderReplayExclusion.AFTER_KNOWLEDGE_CUTOFF,)


def test_synthetic_temporal_cutoff_regression_excludes_late_material_metadata() -> None:
    result = replay_provider_evidence(_bakeoff(), (_record(hour=13),), _query(12))

    assert result.contract_included == ()
    assert len(result.contract_excluded) == 1
    decision = result.contract_excluded[0]
    assert decision.evidence.subject_label == "synthetic temporal-cutoff regression"
    assert decision.contract_exclusions == (ProviderReplayExclusion.AFTER_KNOWLEDGE_CUTOFF,)


@pytest.mark.parametrize(
    ("provenance_state", "entitlement_state", "expected_exclusion"),
    [
        pytest.param(
            ProviderEvidenceState.UNKNOWN,
            ProviderEvidenceState.SUPPORTED,
            ProviderReplayExclusion.PROVENANCE_UNKNOWN,
            id="unknown-provenance",
        ),
        pytest.param(
            ProviderEvidenceState.UNAVAILABLE,
            ProviderEvidenceState.SUPPORTED,
            ProviderReplayExclusion.PROVENANCE_UNAVAILABLE,
            id="unavailable-provenance",
        ),
        pytest.param(
            ProviderEvidenceState.SUPPORTED,
            ProviderEvidenceState.UNKNOWN,
            ProviderReplayExclusion.ENTITLEMENT_UNKNOWN,
            id="unknown-entitlement",
        ),
        pytest.param(
            ProviderEvidenceState.SUPPORTED,
            ProviderEvidenceState.UNAVAILABLE,
            ProviderReplayExclusion.ENTITLEMENT_UNAVAILABLE,
            id="unavailable-entitlement",
        ),
    ],
)
def test_replay_retains_unknown_or_unavailable_provenance_and_entitlement_exclusions(
    provenance_state: ProviderEvidenceState,
    entitlement_state: ProviderEvidenceState,
    expected_exclusion: ProviderReplayExclusion,
) -> None:
    record = _record(
        hour=1,
        provenance_state=provenance_state,
        entitlement_state=entitlement_state,
    )

    result = replay_provider_evidence(_bakeoff(), (record,), _query())
    decision = result.decisions[0]

    assert result.contract_included == ()
    assert result.contract_excluded == (decision,)
    assert decision.evidence is record
    assert decision.contract_exclusions == (expected_exclusion,)


def test_unknown_applicable_evidence_blocks_contract_and_composite_outcomes() -> None:
    bakeoff = _bakeoff(fmp_state=ProviderEvidenceState.UNKNOWN)
    composite = bakeoff.composite_outcome_at(_query())
    record = _record(hour=1)
    decision = replay_provider_evidence(bakeoff, (record,), _query()).decisions[0]

    assert composite.contract_eligible is False
    assert composite.contract_blocked_capabilities == (
        ProviderCapability.ESTIMATE_HISTORY,
        ProviderCapability.NEWS_LATENCY,
    )
    assert decision.contract_exclusions == (ProviderReplayExclusion.PROVIDER_CONTRACT_BLOCKED,)
    assert decision.provider_blocked_capabilities == (
        ProviderCapability.ESTIMATE_HISTORY,
        ProviderCapability.NEWS_LATENCY,
    )


def test_replay_result_requires_original_record_identity_and_order() -> None:
    bakeoff = _bakeoff()
    visible_record = _record(evidence_id="visible-synthetic-metadata", hour=1)
    late_record = _record(hour=13)
    replay = replay_provider_evidence(bakeoff, (visible_record, late_record), _query())

    with pytest.raises(ValueError, match="record identities in order"):
        ProviderReplayResult(
            bakeoff,
            _query(),
            (visible_record, late_record),
            tuple(reversed(replay.decisions)),
        )


def test_replay_query_rejects_a_knowledge_cutoff_after_as_of() -> None:
    query = _query()
    invalid_cutoffs = replace(query.cutoffs, recording_cutoff=_time(13))

    with pytest.raises(ValueError, match="no later than as_of"):
        ProviderReplayQuery(query.as_of, invalid_cutoffs)
