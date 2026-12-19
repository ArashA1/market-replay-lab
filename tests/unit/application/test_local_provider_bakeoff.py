"""Application coverage for local provider evaluation and replay contract orchestration."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from ai_trading_lab.application.provider_bakeoff import (
    LocalProviderBakeoffReport,
    ProviderEligibility,
    run_local_provider_bakeoff,
)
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
    ProviderReplayQuery,
    ReplayMateriality,
    replay_provider_evidence,
)
from ai_trading_lab.domain.temporal import TimestampQuality, UtcTimestamp


def _time(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 7, 29, hour, tzinfo=UTC))


def _timeline(hour: int = 1) -> KnowledgeTimeline:
    return KnowledgeTimeline(
        Availability(_time(hour), TimestampQuality.KNOWN, _time(hour + 1)),
        _time(hour + 2),
        _time(hour + 3),
    )


def _revision(label: str, hour: int = 1) -> RevisionMetadata:
    return RevisionMetadata(RevisionKind.ORIGINAL, VersionRef(label), None, _time(hour))


def _query() -> ProviderReplayQuery:
    cutoff = _time(12)
    return ProviderReplayQuery(cutoff, KnowledgeCutoffs(cutoff, cutoff, cutoff, cutoff, cutoff))


def _applicability(provider: ProviderCandidate) -> tuple[ProviderCapability, ...]:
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
    origin: ProviderEvidenceOrigin = ProviderEvidenceOrigin.LOCAL_DOCUMENTATION_METADATA,
) -> ProviderEvaluation:
    details = (
        EmpiricalEvidenceDetails("source-reference", "entitlement-basis", _time(1))
        if origin is ProviderEvidenceOrigin.SOURCED_EMPIRICAL
        else None
    )
    capabilities = _applicability(provider)
    return ProviderEvaluation(
        provider,
        capabilities,
        tuple(
            ProviderCapabilityEvidence(
                provider,
                capability,
                ProviderEvidenceState.SUPPORTED,
                origin,
                f"local-{provider.value}-{capability.value}",
                _timeline(),
                _revision(f"{provider.value}-{capability.value}-v1"),
                details,
            )
            for capability in capabilities
        ),
    )


def _bakeoff(
    origin: ProviderEvidenceOrigin = ProviderEvidenceOrigin.LOCAL_DOCUMENTATION_METADATA,
) -> ProviderBakeoff:
    return ProviderBakeoff(
        tuple(_evaluation(provider, origin=origin) for provider in ProviderCandidate)
    )


def _synthetic_temporal_cutoff_record(hour: int = 13) -> ProviderReplayEvidence:
    return ProviderReplayEvidence(
        "synthetic-temporal-cutoff-regression",
        "synthetic temporal-cutoff regression",
        ProviderCandidate.FMP_BASIC,
        ReplayMateriality.MATERIAL,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceOrigin.LOCAL_SYNTHETIC_REPLAY,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceState.SUPPORTED,
        _timeline(hour),
        _revision("synthetic-temporal-cutoff-regression-v1", hour),
    )


def _sourced_contract_record(hour: int = 1) -> ProviderReplayEvidence:
    return ProviderReplayEvidence(
        "structurally-complete-sourced-evidence",
        "structurally complete sourced evidence",
        ProviderCandidate.FMP_BASIC,
        ReplayMateriality.MATERIAL,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceOrigin.SOURCED_EMPIRICAL,
        ProviderEvidenceState.SUPPORTED,
        ProviderEvidenceState.SUPPORTED,
        _timeline(hour),
        _revision("structurally-complete-sourced-evidence-v1", hour),
        EmpiricalEvidenceDetails(
            "retained-source-reference",
            "retained-entitlement-basis",
            _time(hour),
        ),
    )


def test_local_report_exposes_provider_and_composite_contract_outcomes_without_production_use() -> (
    None
):
    report = run_local_provider_bakeoff(
        _bakeoff(),
        (_synthetic_temporal_cutoff_record(),),
        _query(),
    )

    assert tuple(item.provider for item in report.eligibility) == tuple(ProviderCandidate)
    assert all(item.contract_valid for item in report.eligibility)
    assert all(item.empirical_evidence_complete is False for item in report.eligibility)
    assert all(item.production_usable is False for item in report.eligibility)
    assert report.composite.contract_eligible is True
    assert report.composite.empirical_evidence_complete is False
    assert report.composite.production_usable is False
    assert report.replay.contract_included == ()


def test_local_documentation_metadata_cannot_make_a_provider_production_usable() -> None:
    eligibility = ProviderEligibility(_evaluation(ProviderCandidate.SEC_EDGAR), _query())

    assert eligibility.applicable_capabilities == (
        ProviderCapability.EARNINGS_TIMING,
        ProviderCapability.PROVENANCE,
    )
    assert eligibility.contract_valid is True
    assert eligibility.empirical_evidence_complete is False
    assert eligibility.production_usable is False


def test_structurally_complete_sourced_metadata_still_fails_closed_for_the_local_report() -> None:
    report = run_local_provider_bakeoff(
        _bakeoff(ProviderEvidenceOrigin.SOURCED_EMPIRICAL),
        (_sourced_contract_record(),),
        _query(),
    )

    assert all(item.empirical_evidence_complete for item in report.eligibility)
    assert all(item.production_usable is False for item in report.eligibility)
    assert report.composite.empirical_evidence_complete is True
    assert report.composite.production_usable is False
    assert report.replay.decisions[0].empirical_evidence_complete is True
    assert report.replay.decisions[0].production_usable is False


def test_direct_report_construction_rejects_noncanonical_replay_bakeoff() -> None:
    canonical_bakeoff = _bakeoff()
    noncanonical_bakeoff = _bakeoff(ProviderEvidenceOrigin.SOURCED_EMPIRICAL)
    records = (_synthetic_temporal_cutoff_record(hour=1),)
    replay = replay_provider_evidence(noncanonical_bakeoff, records, _query())

    with pytest.raises(ValueError, match="report canonical bakeoff"):
        LocalProviderBakeoffReport(canonical_bakeoff, records, replay)


def test_local_report_binds_the_original_declared_record_tuple() -> None:
    records = (_synthetic_temporal_cutoff_record(),)

    report = run_local_provider_bakeoff(_bakeoff(), records, _query())

    assert report.records is records
    assert report.replay.records is records
    assert report.replay.decisions[0].evidence is records[0]
