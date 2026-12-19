"""Tests for deterministic, dimension-preserving Milestone 5 candidate ranking."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from ai_trading_lab.application.candidate_ranking import RankResearchCandidates
from ai_trading_lab.domain.data import (
    Availability,
    ContentIdentity,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    QualityAssessment,
    QualityStatus,
    RawArtifact,
    RevisionKind,
    RevisionMetadata,
    SourceReference,
)
from ai_trading_lab.domain.earnings import (
    ActionabilityAssessment,
    ActionabilityInputs,
    ActionabilityPolicy,
    EarningsReactionState,
    ReactionAssessment,
    ReactionSignal,
    ReactionTransition,
    assess_actionability,
    evidence_reference_for_span,
)
from ai_trading_lab.domain.experiments import DataSnapshotRef
from ai_trading_lab.domain.identifiers import (
    DataSnapshotId,
    EvidenceId,
    InstrumentId,
    ProvenanceId,
    PublicDocumentId,
    RankingPolicyId,
    RawArtifactId,
    RecommendationId,
    ResearchCandidateId,
    StrategyId,
    VersionRef,
)
from ai_trading_lab.domain.instruments import AssetClass, InstrumentRef
from ai_trading_lab.domain.public_signals import (
    AcquisitionMetadata,
    PublicDocumentEnvelope,
    PublicSourcePolicy,
    public_source_policy_definition,
)
from ai_trading_lab.domain.ranking import (
    CandidateRankingPolicy,
    DimensionOrder,
    RankedCandidate,
    RankedCandidateSet,
    RankingDimensionRule,
    ResearchCandidate,
)
from ai_trading_lab.domain.recommendations import (
    AbstentionReason,
    Recommendation,
    RecommendationAction,
)
from ai_trading_lab.domain.scoring import (
    DimensionScore,
    Scorecard,
    ScoreDimension,
    ScoreScale,
)
from ai_trading_lab.domain.strategies import StrategyRef, TradingHorizon
from ai_trading_lab.domain.temporal import TimestampQuality, UtcTimestamp
from ai_trading_lab.domain.timing import (
    DecisionHorizon,
    EvidenceSpan,
    EvidenceTiming,
    RecommendationEvidenceContext,
    ValidityWindow,
)


def _time(hour: int) -> UtcTimestamp:
    return UtcTimestamp(datetime(2026, 8, 8, hour, tzinfo=UTC))


def _evidence_span(identifier: str) -> EvidenceSpan:
    content = b"<reaction>ranking-evidence</reaction>"
    policy = PublicSourcePolicy.SYNTHETIC_RETAIN_EXACT_BYTES
    definition = public_source_policy_definition(policy)
    source = SourceReference(
        definition.source_id, f"https://{definition.allowed_hosts[0]}/ranking-{identifier}"
    )
    artifact = RawArtifact(
        RawArtifactId(f"raw-ranking-{identifier}"),
        ProvenanceId(f"provenance-ranking-{identifier}"),
        source,
        ContentIdentity.from_bytes(content),
        Availability(_time(1), TimestampQuality.KNOWN, _time(2)),
        _time(4),
        QualityAssessment(QualityStatus.ACCEPTED),
        content_type="application/xml",
    )
    document = PublicDocumentEnvelope(
        PublicDocumentId(f"document-ranking-{identifier}"),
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
    text = "ranking-evidence"
    start = content.index(text.encode("utf-8"))
    return EvidenceSpan(
        evidence_reference_for_span(EvidenceId(f"evidence-{identifier}"), document),
        document,
        start,
        start + len(text.encode("utf-8")),
        text,
    )


def _alternate_span_reusing_evidence(span: EvidenceSpan) -> EvidenceSpan:
    """Create a distinct retained document that improperly reuses a lightweight EvidenceRef."""
    content = b"<reaction>alternate-document-evidence</reaction>"
    document = span.document
    content_identity = ContentIdentity.from_bytes(content)
    artifact = replace(
        document.artifact,
        artifact_id=RawArtifactId(f"{document.artifact.artifact_id.value}-alternate"),
        content=content_identity,
    )
    acquisition = replace(
        document.acquisition,
        content=content_identity,
        byte_length=len(content),
    )
    alternate_document = replace(
        document,
        document_id=PublicDocumentId(f"{document.document_id.value}-alternate"),
        artifact=artifact,
        acquisition=acquisition,
        raw_bytes=content,
        timeline=None,
    )
    text = "alternate-document-evidence"
    start = content.index(text.encode("utf-8"))
    return EvidenceSpan(span.evidence, alternate_document, start, start + len(text), text)


def _context(
    spans: tuple[EvidenceSpan, ...], decision_at: UtcTimestamp
) -> RecommendationEvidenceContext:
    timeline = KnowledgeTimeline(
        Availability(_time(1), TimestampQuality.KNOWN, _time(2)), _time(3), _time(4)
    )
    return RecommendationEvidenceContext(
        decision_at,
        KnowledgeCutoffs(decision_at, decision_at, decision_at, decision_at, decision_at),
        (
            *(
                EvidenceTiming(
                    span,
                    timeline,
                    RevisionMetadata(
                        RevisionKind.ORIGINAL, VersionRef("evidence-v1"), None, _time(1)
                    ),
                )
                for span in spans
            ),
        ),
    )


def _assessment(
    span: EvidenceSpan,
    context: RecommendationEvidenceContext,
    expected_action: RecommendationAction = RecommendationAction.LONG,
    reaction: ReactionAssessment | None = None,
) -> ActionabilityAssessment:
    inputs = ActionabilityInputs(
        RecommendationAction.LONG,
        reaction or _confirmed_reaction(span),
        Decimal("10.25"),
        None if expected_action is RecommendationAction.WAIT else Decimal("2000000"),
        Decimal("0.01"),
        None,
        Decimal("0.02"),
        Decimal("0.05"),
        QualityAssessment(QualityStatus.ACCEPTED),
        (span,),
        context,
    )
    return assess_actionability(
        inputs,
        ActionabilityPolicy(Decimal("1000000"), Decimal("0.03"), Decimal("0.03"), Decimal("0.10")),
    )


def _confirmed_reaction(span: EvidenceSpan) -> ReactionAssessment:
    candidate = ReactionTransition(
        None,
        ReactionSignal.CANDIDATE_OBSERVED,
        EarningsReactionState.CANDIDATE,
        (span,),
    )
    confirmation = ReactionTransition(
        EarningsReactionState.CANDIDATE,
        ReactionSignal.CONFIRMATION_OBSERVED,
        EarningsReactionState.CONFIRMED,
        (span,),
    )
    return ReactionAssessment(EarningsReactionState.CONFIRMED, (span,), (candidate, confirmation))


def _candidate(
    identifier: str,
    *,
    direction: str,
    action: RecommendationAction = RecommendationAction.LONG,
    valid_to: int = 15,
    actionability_action: RecommendationAction = RecommendationAction.LONG,
) -> ResearchCandidate:
    decision_at = _time(9)
    span = _evidence_span(identifier)
    context = _context((span,), decision_at)
    scale = ScoreScale(name="raw", minimum=Decimal("-1"), maximum=Decimal("1"))
    components = (
        DimensionScore(
            dimension=ScoreDimension.DIRECTION,
            value=Decimal(direction),
            scale=scale,
            methodology_version=VersionRef("score-v1"),
            evidence_spans=(span,),
        ),
        DimensionScore(
            dimension=ScoreDimension.RESEARCH_STRENGTH,
            value=Decimal("0.30"),
            scale=scale,
            methodology_version=VersionRef("score-v1"),
            evidence_spans=(span,),
        ),
        DimensionScore(
            dimension=ScoreDimension.CORPORATE_INSIDER,
            value=Decimal("0.10"),
            scale=scale,
            methodology_version=VersionRef("score-v1"),
            evidence_spans=(span,),
        ),
        DimensionScore(
            dimension=ScoreDimension.CONGRESSIONAL,
            value=Decimal("-0.10"),
            scale=scale,
            methodology_version=VersionRef("score-v1"),
            evidence_spans=(span,),
        ),
        DimensionScore(
            dimension=ScoreDimension.TRADEABILITY,
            value=Decimal("0.20"),
            scale=scale,
            methodology_version=VersionRef("score-v1"),
            evidence_spans=(span,),
        ),
        DimensionScore(
            dimension=ScoreDimension.LIQUIDITY,
            value=Decimal("0.20"),
            scale=scale,
            methodology_version=VersionRef("score-v1"),
            evidence_spans=(span,),
        ),
        DimensionScore(
            dimension=ScoreDimension.EVENT_RISK,
            value=Decimal("0.20"),
            scale=scale,
            methodology_version=VersionRef("score-v1"),
            evidence_spans=(span,),
        ),
        DimensionScore(
            dimension=ScoreDimension.DATA_QUALITY,
            value=Decimal("0.20"),
            scale=scale,
            methodology_version=VersionRef("score-v1"),
            evidence_spans=(span,),
        ),
    )
    instrument = InstrumentRef(InstrumentId(f"instrument-{identifier}"), AssetClass.EQUITY)
    recommendation = Recommendation(
        id=RecommendationId(f"recommendation-{identifier}"),
        instrument=instrument,
        action=action,
        horizon=TradingHorizon.SWING,
        decision_horizon=DecisionHorizon.MULTI_SESSION_SWING,
        strategy=StrategyRef(StrategyId("earnings-strategy"), VersionRef("strategy-v1")),
        decision_at=decision_at,
        evidence_context=context,
        validity=ValidityWindow(decision_at, _time(valid_to)),
        data_snapshot=DataSnapshotRef(
            DataSnapshotId("snapshot-v1"), VersionRef("data-v1"), _time(8)
        ),
        scorecard=Scorecard(
            instrument=instrument,
            horizon=TradingHorizon.SWING,
            evaluated_at=_time(8),
            feature_version=VersionRef("features-v1"),
            scores=components,
        ),
        cost_assumption_version=VersionRef("cost-v1"),
        rationale="Synthetic research candidate.",
        supporting_evidence=(
            () if action in {RecommendationAction.WAIT, RecommendationAction.NO_TRADE} else (span,)
        ),
        abstention_reason=AbstentionReason.OTHER
        if action in {RecommendationAction.WAIT, RecommendationAction.NO_TRADE}
        else None,
    )
    reaction = _confirmed_reaction(span)
    assessment = _assessment(span, context, actionability_action, reaction)
    return ResearchCandidate(
        ResearchCandidateId(identifier),
        recommendation,
        reaction,
        assessment,
    )


def test_ranking_uses_explicit_dimension_rules_then_stable_identity_and_retains_exclusions() -> (
    None
):
    policy = CandidateRankingPolicy(
        RankingPolicyId("earnings-ranking"),
        VersionRef("ranking-v1"),
        (
            RankingDimensionRule(ScoreDimension.DIRECTION, DimensionOrder.HIGHER_FIRST),
            RankingDimensionRule(ScoreDimension.RESEARCH_STRENGTH, DimensionOrder.HIGHER_FIRST),
        ),
    )
    ranked = RankResearchCandidates(policy).execute(
        (
            _candidate("candidate-b", direction="0.40"),
            _candidate("candidate-a", direction="0.40"),
            _candidate(
                "candidate-wait",
                direction="0.90",
                action=RecommendationAction.WAIT,
                actionability_action=RecommendationAction.WAIT,
            ),
            _candidate("candidate-expired", direction="0.99", valid_to=10),
        ),
        _time(12),
    )

    assert ranked.policy.version == VersionRef("ranking-v1")
    assert [item.candidate.candidate_id.value for item in ranked.included] == [
        "candidate-a",
        "candidate-b",
    ]
    assert ranked.included[0].score_components[0].dimension is ScoreDimension.DIRECTION
    assert ranked.included[0].score_components[1].dimension is ScoreDimension.RESEARCH_STRENGTH
    assert {component.dimension for component in ranked.included[0].score_components} == {
        ScoreDimension.DIRECTION,
        ScoreDimension.RESEARCH_STRENGTH,
        ScoreDimension.CORPORATE_INSIDER,
        ScoreDimension.CONGRESSIONAL,
        ScoreDimension.TRADEABILITY,
        ScoreDimension.LIQUIDITY,
        ScoreDimension.EVENT_RISK,
        ScoreDimension.DATA_QUALITY,
    }
    assert {item.exclusion_reason for item in ranked.excluded} == {
        "recommendation_abstains",
        "recommendation_expired",
    }


def test_ranking_policy_cannot_bypass_mandatory_score_dimensions() -> None:
    policy = CandidateRankingPolicy(
        RankingPolicyId("direction-only-ranking"),
        VersionRef("ranking-v1"),
        (RankingDimensionRule(ScoreDimension.DIRECTION, DimensionOrder.HIGHER_FIRST),),
    )
    candidate = _candidate("candidate-partial-scorecard", direction="0.40")
    object.__setattr__(
        candidate.recommendation,
        "scorecard",
        replace(
            candidate.recommendation.scorecard,
            scores=(candidate.recommendation.scorecard.scores[0],),
        ),
    )

    ranked = RankResearchCandidates(policy).execute((candidate,), _time(12))

    assert ranked.included == ()
    assert ranked.excluded[0].exclusion_reason == (
        "required_score_dimensions_missing:tradeability,liquidity,event_risk,"
        "corporate_insider,congressional,data_quality"
    )


def test_ranking_excludes_a_candidate_before_its_decision_time() -> None:
    policy = CandidateRankingPolicy(
        RankingPolicyId("earnings-ranking"),
        VersionRef("ranking-v1"),
        (RankingDimensionRule(ScoreDimension.DIRECTION, DimensionOrder.HIGHER_FIRST),),
    )
    ranked = RankResearchCandidates(policy).execute(
        (_candidate("candidate-before-decision", direction="0.90"),), _time(8)
    )

    assert ranked.included == ()
    assert ranked.excluded[0].exclusion_reason == "recommendation_before_decision"


def test_ranking_excludes_directly_constructed_candidates_without_context_bound_evidence() -> None:
    policy = CandidateRankingPolicy(
        RankingPolicyId("earnings-ranking"),
        VersionRef("ranking-v1"),
        (RankingDimensionRule(ScoreDimension.DIRECTION, DimensionOrder.HIGHER_FIRST),),
    )
    reaction_mismatch = _candidate("candidate-reaction-mismatch", direction="0.40")
    actionability_mismatch = _candidate("candidate-actionability-mismatch", direction="0.40")
    foreign_span = _evidence_span("foreign")
    foreign_context = _context((foreign_span,), _time(9))

    directly_constructed_reaction_mismatch = ResearchCandidate(
        reaction_mismatch.candidate_id,
        reaction_mismatch.recommendation,
        _confirmed_reaction(foreign_span),
        reaction_mismatch.actionability,
    )
    directly_constructed_actionability_mismatch = ResearchCandidate(
        actionability_mismatch.candidate_id,
        actionability_mismatch.recommendation,
        actionability_mismatch.reaction,
        _assessment(foreign_span, foreign_context),
    )

    ranked = RankResearchCandidates(policy).execute(
        (directly_constructed_reaction_mismatch, directly_constructed_actionability_mismatch),
        _time(9),
    )

    assert ranked.included == ()
    assert {item.exclusion_reason for item in ranked.excluded} == {
        "reaction_evidence_not_bound_to_recommendation_context",
        "actionability_evidence_context_mismatch",
    }


def test_ranking_requires_context_evidence_to_be_cited_by_the_recommendation() -> None:
    policy = CandidateRankingPolicy(
        RankingPolicyId("earnings-ranking"),
        VersionRef("ranking-v1"),
        (RankingDimensionRule(ScoreDimension.DIRECTION, DimensionOrder.HIGHER_FIRST),),
    )
    candidate = _candidate("candidate-uncited", direction="0.40")
    foreign_span = _evidence_span("uncited")
    expanded_context = _context((candidate.reaction.evidence[0], foreign_span), _time(9))
    uncited_recommendation = replace(candidate.recommendation, evidence_context=expanded_context)
    uncited_reaction = ResearchCandidate(
        candidate.candidate_id,
        uncited_recommendation,
        _confirmed_reaction(foreign_span),
        _assessment(
            foreign_span,
            expanded_context,
            reaction=_confirmed_reaction(foreign_span),
        ),
    )
    uncited_actionability = ResearchCandidate(
        ResearchCandidateId("candidate-uncited-actionability"),
        uncited_recommendation,
        candidate.reaction,
        _assessment(foreign_span, expanded_context, reaction=candidate.reaction),
    )

    ranked = RankResearchCandidates(policy).execute(
        (uncited_reaction, uncited_actionability), _time(9)
    )

    assert ranked.included == ()
    assert {item.exclusion_reason for item in ranked.excluded} == {
        "reaction_evidence_not_cited_by_recommendation",
        "actionability_evidence_not_cited_by_recommendation",
    }


def test_context_rejects_document_evidence_with_a_forged_earlier_timing() -> None:
    candidate = _candidate("candidate-forged-timing", direction="0.40")
    forged_timeline = KnowledgeTimeline(
        Availability(_time(0), TimestampQuality.KNOWN, _time(0)), _time(0), _time(0)
    )
    with pytest.raises(ValueError, match="must not predate immutable document availability"):
        RecommendationEvidenceContext(
            _time(9),
            KnowledgeCutoffs(_time(9), _time(9), _time(9), _time(9), _time(9)),
            (
                EvidenceTiming(
                    candidate.reaction.evidence[0],
                    forged_timeline,
                    RevisionMetadata(
                        RevisionKind.ORIGINAL, VersionRef("forged-timing-v1"), None, _time(0)
                    ),
                ),
            ),
        )


def test_context_rejects_actionability_evidence_with_a_forged_earlier_timing() -> None:
    candidate = _candidate("candidate-forged-actionability-timing", direction="0.40")
    foreign_span = _evidence_span("forged-actionability-timing")
    forged_timeline = KnowledgeTimeline(
        Availability(_time(0), TimestampQuality.KNOWN, _time(0)), _time(0), _time(0)
    )
    original_timing = candidate.recommendation.evidence_context.evidence_timings[0]
    with pytest.raises(ValueError, match="must not predate immutable document availability"):
        RecommendationEvidenceContext(
            _time(9),
            KnowledgeCutoffs(_time(9), _time(9), _time(9), _time(9), _time(9)),
            (
                original_timing,
                EvidenceTiming(
                    foreign_span,
                    forged_timeline,
                    RevisionMetadata(
                        RevisionKind.ORIGINAL,
                        VersionRef("forged-actionability-timing-v1"),
                        None,
                        _time(0),
                    ),
                ),
            ),
        )


def test_ranking_rejects_alternate_document_reusing_a_lightweight_evidence_reference() -> None:
    candidate = _candidate("candidate-alternate-document", direction="0.40")
    alternate_span = _alternate_span_reusing_evidence(candidate.reaction.evidence[0])
    alternate_context = _context((alternate_span,), _time(9))
    with pytest.raises(ValueError, match="every cited evidence span"):
        replace(candidate.recommendation, evidence_context=alternate_context)


def test_actionability_assessment_rejects_a_direct_assertion_without_matching_proof() -> None:
    candidate = _candidate("candidate-direct-assertion", direction="0.40")

    with pytest.raises(ValueError, match="must match deterministic evaluation"):
        ActionabilityAssessment(
            RecommendationAction.LONG,
            None,
            ("direct_assertion",),
            candidate.actionability.inputs,
            candidate.actionability.policy,
        )


@pytest.mark.parametrize(
    ("candidate", "as_of"),
    (
        (
            _candidate(
                "ranked-wait",
                direction="0.40",
                action=RecommendationAction.WAIT,
                actionability_action=RecommendationAction.WAIT,
            ),
            _time(12),
        ),
        (_candidate("ranked-expired", direction="0.40", valid_to=10), _time(12)),
    ),
)
def test_direct_ranked_candidate_rejects_wait_or_expired_inclusion(
    candidate: ResearchCandidate, as_of: UtcTimestamp
) -> None:
    policy = CandidateRankingPolicy(
        RankingPolicyId("earnings-ranking"),
        VersionRef("ranking-v1"),
        (RankingDimensionRule(ScoreDimension.DIRECTION, DimensionOrder.HIGHER_FIRST),),
    )

    with pytest.raises(ValueError, match="must be eligible"):
        RankedCandidate(
            candidate,
            policy,
            as_of,
            candidate.recommendation.scorecard.scores,
            True,
            1,
        )


def test_direct_ranked_candidate_rejects_invalid_reaction_context_inclusion() -> None:
    policy = CandidateRankingPolicy(
        RankingPolicyId("earnings-ranking"),
        VersionRef("ranking-v1"),
        (RankingDimensionRule(ScoreDimension.DIRECTION, DimensionOrder.HIGHER_FIRST),),
    )
    candidate = _candidate("ranked-invalid-reaction", direction="0.40")
    invalid_reaction = ResearchCandidate(
        candidate.candidate_id,
        candidate.recommendation,
        _confirmed_reaction(_evidence_span("ranked-invalid-reaction-foreign")),
        candidate.actionability,
    )

    with pytest.raises(ValueError, match="must be eligible"):
        RankedCandidate(
            invalid_reaction,
            policy,
            _time(12),
            invalid_reaction.recommendation.scorecard.scores,
            True,
            1,
        )


def test_direct_ranked_candidate_set_rejects_a_stale_included_candidate() -> None:
    policy = CandidateRankingPolicy(
        RankingPolicyId("earnings-ranking"),
        VersionRef("ranking-v1"),
        (RankingDimensionRule(ScoreDimension.DIRECTION, DimensionOrder.HIGHER_FIRST),),
    )
    candidate = _candidate("ranked-set-stale", direction="0.40")
    included_at_decision = RankedCandidate(
        candidate,
        policy,
        _time(9),
        candidate.recommendation.scorecard.scores,
        True,
        1,
    )

    with pytest.raises(ValueError, match="exact policy and as_of"):
        RankedCandidateSet(policy, _time(16), (included_at_decision,), ())


def test_direct_ranked_candidate_set_requires_policy_sort_and_identity_tie_order() -> None:
    policy = CandidateRankingPolicy(
        RankingPolicyId("earnings-ranking"),
        VersionRef("ranking-v1"),
        (RankingDimensionRule(ScoreDimension.DIRECTION, DimensionOrder.HIGHER_FIRST),),
    )
    high_score = _candidate("ranked-set-high", direction="0.90")
    low_score = _candidate("ranked-set-low", direction="0.10")
    tied_a = _candidate("ranked-set-tied-a", direction="0.50")
    tied_b = _candidate("ranked-set-tied-b", direction="0.50")

    with pytest.raises(ValueError, match="lexicographic order"):
        RankedCandidateSet(
            policy,
            _time(12),
            (
                RankedCandidate(
                    low_score,
                    policy,
                    _time(12),
                    low_score.recommendation.scorecard.scores,
                    True,
                    1,
                ),
                RankedCandidate(
                    high_score,
                    policy,
                    _time(12),
                    high_score.recommendation.scorecard.scores,
                    True,
                    2,
                ),
            ),
            (),
        )

    with pytest.raises(ValueError, match="identity tie order"):
        RankedCandidateSet(
            policy,
            _time(12),
            (
                RankedCandidate(
                    tied_b,
                    policy,
                    _time(12),
                    tied_b.recommendation.scorecard.scores,
                    True,
                    1,
                ),
                RankedCandidate(
                    tied_a,
                    policy,
                    _time(12),
                    tied_a.recommendation.scorecard.scores,
                    True,
                    2,
                ),
            ),
            (),
        )
