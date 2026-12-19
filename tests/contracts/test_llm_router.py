"""Contract tests for the inactive, untrusted Milestone 5 LLM routing boundary."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from ai_trading_lab.application.earnings_analysis import (
    DeterministicLLMCandidateValidator,
    LLMValidationStatus,
)
from ai_trading_lab.application.ports.llm_router import (
    InactiveLLMRoutingPolicy,
    LLMClaim,
    LLMRouteAlias,
    LLMRouter,
    LLMRouterRequest,
    LLMRouterResponse,
    LLMTask,
)
from ai_trading_lab.domain.data import (
    Availability,
    ContentIdentity,
    QualityAssessment,
    QualityFinding,
    QualitySeverity,
    QualityStatus,
    RawArtifact,
    SourceReference,
)
from ai_trading_lab.domain.earnings import evidence_reference_for_span
from ai_trading_lab.domain.identifiers import (
    EvidenceId,
    ProvenanceId,
    PublicDocumentId,
    RawArtifactId,
    VersionRef,
)
from ai_trading_lab.domain.public_signals import (
    AcquisitionMetadata,
    PublicDocumentEnvelope,
    PublicSourcePolicy,
    public_source_policy_definition,
)
from ai_trading_lab.domain.temporal import TimestampQuality, UtcTimestamp
from ai_trading_lab.domain.timing import EvidenceSpan


def _time(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 8, hour, tzinfo=UTC))


def _span() -> EvidenceSpan:
    content = b"<release>EQUITY</release>"
    policy = PublicSourcePolicy.SYNTHETIC_RETAIN_EXACT_BYTES
    definition = public_source_policy_definition(policy)
    source = SourceReference(definition.source_id, f"https://{definition.allowed_hosts[0]}/router")
    artifact = RawArtifact(
        RawArtifactId("raw-router"),
        ProvenanceId("provenance-router"),
        source,
        ContentIdentity.from_bytes(content),
        Availability(_time(1), TimestampQuality.KNOWN, _time(2)),
        _time(4),
        QualityAssessment(QualityStatus.ACCEPTED),
        content_type="application/xml",
    )
    document = PublicDocumentEnvelope(
        PublicDocumentId("document-router"),
        definition.source_kind,
        artifact,
        definition.retention,
        definition.retention_terms_version,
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
    start = content.index(b"EQUITY")
    return EvidenceSpan(
        evidence_reference_for_span(EvidenceId("router-evidence"), document),
        document,
        start,
        start + len(b"EQUITY"),
        "EQUITY",
    )


def _quarantined_span() -> EvidenceSpan:
    span = _span()
    quarantined_artifact = replace(
        span.document.artifact,
        quality=QualityAssessment(
            QualityStatus.QUARANTINED,
            (QualityFinding("synthetic-quarantine", QualitySeverity.ERROR, "Synthetic."),),
        ),
    )
    return replace(span, document=replace(span.document, artifact=quarantined_artifact))


class DeterministicRouterDouble:
    """Test-only deterministic double; no provider SDK, network, credentials, or environment access."""

    def __init__(self, response: LLMRouterResponse) -> None:
        self.response = response

    def route(self, request: LLMRouterRequest) -> LLMRouterResponse:
        del request
        return self.response


def test_router_contract_accepts_exact_requested_spans_from_a_deterministic_test_double() -> None:
    span = _span()
    request = LLMRouterRequest(
        "request-1", LLMTask.STRUCTURED_EXTRACTION, VersionRef("schema-v1"), _time(4), (span,)
    )
    response = LLMRouterResponse(
        "request-1",
        LLMTask.STRUCTURED_EXTRACTION,
        VersionRef("schema-v1"),
        _time(5),
        (LLMClaim("earnings.actual_eps", "1.40", (span,)),),
    )
    router: LLMRouter = DeterministicRouterDouble(response)

    result = DeterministicLLMCandidateValidator().validate(request, router.route(request))

    assert result.status is LLMValidationStatus.ACCEPTED
    assert result.response.claims[0].candidate_value == "1.40"
    assert not hasattr(router, "execute_order")


def test_router_validator_rejects_mismatched_timing_or_unrequested_evidence_and_abstains_empty() -> (
    None
):
    span = _span()
    request = LLMRouterRequest(
        "request-1", LLMTask.CLASSIFICATION, VersionRef("schema-v1"), _time(4), (span,)
    )
    wrong_time = LLMRouterResponse(
        "request-1", LLMTask.CLASSIFICATION, VersionRef("schema-v1"), _time(3), ()
    )
    assert (
        DeterministicLLMCandidateValidator().validate(request, wrong_time).status
        is LLMValidationStatus.REJECTED
    )

    empty = LLMRouterResponse(
        "request-1", LLMTask.CLASSIFICATION, VersionRef("schema-v1"), _time(5), ()
    )
    assert (
        DeterministicLLMCandidateValidator().validate(request, empty).status
        is LLMValidationStatus.ABSTAINED
    )


@pytest.mark.parametrize("requested_hour", (0, 1, 3))
def test_router_request_rejects_spans_before_source_local_or_recording_availability(
    requested_hour: int,
) -> None:
    with pytest.raises(ValueError, match="source availability, local ingestion, or recording"):
        LLMRouterRequest(
            "too-early-request",
            LLMTask.STRUCTURED_EXTRACTION,
            VersionRef("schema-v1"),
            _time(requested_hour),
            (_span(),),
        )


def test_router_request_rejects_quarantined_evidence_artifacts() -> None:
    with pytest.raises(ValueError, match="evidence artifacts must all have accepted quality"):
        LLMRouterRequest(
            "quarantined-request",
            LLMTask.STRUCTURED_EXTRACTION,
            VersionRef("schema-v1"),
            _time(4),
            (_quarantined_span(),),
        )


def test_router_validator_defensively_rejects_an_invalid_request_bypassing_constructor() -> None:
    span = _span()
    invalid_request = object.__new__(LLMRouterRequest)
    object.__setattr__(invalid_request, "request_id", "invalid-request")
    object.__setattr__(invalid_request, "task", LLMTask.STRUCTURED_EXTRACTION)
    object.__setattr__(invalid_request, "schema_version", VersionRef("schema-v1"))
    object.__setattr__(invalid_request, "requested_at", _time(3))
    object.__setattr__(invalid_request, "evidence", (span,))
    response = LLMRouterResponse(
        "invalid-request",
        LLMTask.STRUCTURED_EXTRACTION,
        VersionRef("schema-v1"),
        _time(5),
        (LLMClaim("earnings.actual_eps", "1.40", (span,)),),
    )

    result = DeterministicLLMCandidateValidator().validate(invalid_request, response)

    assert result.status is LLMValidationStatus.REJECTED
    assert result.reason_codes == ("request_contract_invalid",)


def test_router_validator_defensively_rejects_quarantined_request_spans() -> None:
    quarantined_span = _quarantined_span()
    request = object.__new__(LLMRouterRequest)
    object.__setattr__(request, "request_id", "quarantined-request")
    object.__setattr__(request, "task", LLMTask.STRUCTURED_EXTRACTION)
    object.__setattr__(request, "schema_version", VersionRef("schema-v1"))
    object.__setattr__(request, "requested_at", _time(4))
    object.__setattr__(request, "evidence", (quarantined_span,))
    response = LLMRouterResponse(
        "quarantined-request",
        LLMTask.STRUCTURED_EXTRACTION,
        VersionRef("schema-v1"),
        _time(5),
        (LLMClaim("earnings.actual_eps", "1.40", (quarantined_span,)),),
    )

    result = DeterministicLLMCandidateValidator().validate(request, response)

    assert result.status is LLMValidationStatus.REJECTED
    assert result.reason_codes == (
        "request_contract_invalid",
        "request_evidence_artifact_quality_not_accepted",
    )


def test_router_validator_rejects_quarantined_claim_spans() -> None:
    requested_span = _span()
    request = LLMRouterRequest(
        "claim-quarantine-request",
        LLMTask.STRUCTURED_EXTRACTION,
        VersionRef("schema-v1"),
        _time(4),
        (requested_span,),
    )
    response = LLMRouterResponse(
        "claim-quarantine-request",
        LLMTask.STRUCTURED_EXTRACTION,
        VersionRef("schema-v1"),
        _time(5),
        (LLMClaim("earnings.actual_eps", "1.40", (_quarantined_span(),)),),
    )

    result = DeterministicLLMCandidateValidator().validate(request, response)

    assert result.status is LLMValidationStatus.REJECTED
    assert result.reason_codes == (
        "claim_evidence_artifact_quality_not_accepted",
        "claim_references_unrequested_evidence",
    )


def test_inactive_policy_documents_aliases_without_activation_or_vendor_imports() -> None:
    policy = InactiveLLMRoutingPolicy(VersionRef("routing-v1"))
    assert policy.enabled is False
    assert policy.route_for(LLMTask.STRUCTURED_EXTRACTION) is LLMRouteAlias.DEEPSEEK_V4_FLASH
    assert policy.route_for(LLMTask.ESCALATED_REASONING) is LLMRouteAlias.OPENAI_GPT_5_6
    with pytest.raises(ValueError, match="cannot be activated"):
        InactiveLLMRoutingPolicy(VersionRef("routing-v1"), enabled=True)


@pytest.mark.parametrize("field_path", ("action", "decision", "recommendation.action"))
def test_router_claim_cannot_set_financial_decision_authority(field_path: str) -> None:
    with pytest.raises(ValueError, match="cannot set"):
        LLMClaim(field_path, "LONG", (_span(),))


def test_router_validator_rejects_forbidden_claim_bypassing_constructor() -> None:
    span = _span()
    request = LLMRouterRequest(
        "request-1", LLMTask.STRUCTURED_EXTRACTION, VersionRef("schema-v1"), _time(4), (span,)
    )
    claim = object.__new__(LLMClaim)
    object.__setattr__(claim, "field_path", "action")
    object.__setattr__(claim, "candidate_value", "LONG")
    object.__setattr__(claim, "evidence", (span,))
    response = LLMRouterResponse(
        "request-1",
        LLMTask.STRUCTURED_EXTRACTION,
        VersionRef("schema-v1"),
        _time(5),
        (claim,),
    )

    result = DeterministicLLMCandidateValidator().validate(request, response)

    assert result.status is LLMValidationStatus.REJECTED
    assert result.reason_codes == ("claim_contract_invalid",)


def test_router_validator_rejects_malformed_response_or_claim_contract_bypasses() -> None:
    span = _span()
    request = LLMRouterRequest(
        "request-1", LLMTask.STRUCTURED_EXTRACTION, VersionRef("schema-v1"), _time(4), (span,)
    )
    malformed_response = object.__new__(LLMRouterResponse)
    object.__setattr__(malformed_response, "request_id", "request-1")
    object.__setattr__(malformed_response, "task", LLMTask.STRUCTURED_EXTRACTION)
    object.__setattr__(malformed_response, "schema_version", VersionRef("schema-v1"))
    object.__setattr__(malformed_response, "received_at", _time(5))
    object.__setattr__(malformed_response, "claims", ("not-a-claim",))
    assert (
        DeterministicLLMCandidateValidator().validate(request, malformed_response).status
        is LLMValidationStatus.REJECTED
    )

    malformed_claim = object.__new__(LLMClaim)
    object.__setattr__(malformed_claim, "field_path", "earnings.actual_eps")
    object.__setattr__(malformed_claim, "candidate_value", "1.40")
    object.__setattr__(malformed_claim, "evidence", None)
    response = LLMRouterResponse(
        "request-1",
        LLMTask.STRUCTURED_EXTRACTION,
        VersionRef("schema-v1"),
        _time(5),
        (malformed_claim,),
    )
    assert (
        DeterministicLLMCandidateValidator().validate(request, response).status
        is LLMValidationStatus.REJECTED
    )
