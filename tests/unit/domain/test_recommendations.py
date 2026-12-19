"""Tests for explainable recommendations and explicit abstention."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from ai_trading_lab.domain.data import (
    Availability,
    ContentIdentity,
    KnowledgeCutoffs,
    KnowledgeTimeline,
    QualityAssessment,
    QualityFinding,
    QualitySeverity,
    QualityStatus,
    RawArtifact,
    RevisionKind,
    RevisionMetadata,
    SourceReference,
)
from ai_trading_lab.domain.earnings import evidence_reference_for_span
from ai_trading_lab.domain.experiments import DataSnapshotRef
from ai_trading_lab.domain.identifiers import (
    DataSnapshotId,
    EvidenceId,
    InstrumentId,
    ProvenanceId,
    PublicDocumentId,
    RawArtifactId,
    RecommendationId,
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


def _version(value: str = "v1") -> VersionRef:
    return VersionRef(value=value)


def _timestamp(hour: int = 12) -> UtcTimestamp:
    return UtcTimestamp(value=datetime(2026, 8, 5, hour, tzinfo=UTC))


def _instrument(value: str = "instrument-1") -> InstrumentRef:
    return InstrumentRef(
        instrument_id=InstrumentId(value=value),
        asset_class=AssetClass.EQUITY,
    )


def _strategy() -> StrategyRef:
    return StrategyRef(
        strategy_id=StrategyId(value="strategy-1"),
        version=_version("strategy-v2"),
    )


def _evidence_span(value: str = "evidence-1") -> EvidenceSpan:
    content = f"<evidence>{value}</evidence>".encode()
    policy = PublicSourcePolicy.SYNTHETIC_RETAIN_EXACT_BYTES
    definition = public_source_policy_definition(policy)
    source = SourceReference(definition.source_id, f"https://{definition.allowed_hosts[0]}/{value}")
    artifact = RawArtifact(
        RawArtifactId(f"raw-{value}"),
        ProvenanceId(f"provenance-{value}"),
        source,
        ContentIdentity.from_bytes(content),
        Availability(_timestamp(1), TimestampQuality.KNOWN, _timestamp(2)),
        _timestamp(4),
        QualityAssessment(QualityStatus.ACCEPTED),
        content_type="application/xml",
    )
    document = PublicDocumentEnvelope(
        PublicDocumentId(f"document-{value}"),
        definition.source_kind,
        artifact,
        definition.retention,
        definition.retention_terms_version,
        AcquisitionMetadata(
            _timestamp(0),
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
    start = content.index(value.encode("utf-8"))
    return EvidenceSpan(
        evidence_reference_for_span(EvidenceId(value=value), document),
        document,
        start,
        start + len(value.encode("utf-8")),
        value,
    )


def _data_snapshot() -> DataSnapshotRef:
    return DataSnapshotRef(
        snapshot_id=DataSnapshotId(value="snapshot-1"),
        data_version=_version("data-v4"),
        created_at=_timestamp(10),
    )


def _evidence_context(*evidence: EvidenceSpan) -> RecommendationEvidenceContext:
    timeline = KnowledgeTimeline(
        Availability(_timestamp(1), TimestampQuality.KNOWN, _timestamp(2)),
        _timestamp(3),
        _timestamp(4),
    )
    revision = RevisionMetadata(RevisionKind.ORIGINAL, _version("evidence-v1"), None, _timestamp(1))
    return RecommendationEvidenceContext(
        _timestamp(12),
        KnowledgeCutoffs(
            _timestamp(12), _timestamp(12), _timestamp(12), _timestamp(12), _timestamp(12)
        ),
        tuple(EvidenceTiming(span, timeline, revision) for span in evidence),
    )


def _scorecard(
    *,
    instrument: InstrumentRef | None = None,
    horizon: TradingHorizon = TradingHorizon.SWING,
    evaluated_at: UtcTimestamp | None = None,
    evidence_span: EvidenceSpan | None = None,
    dimensions: tuple[ScoreDimension, ...] = (
        ScoreDimension.DIRECTION,
        ScoreDimension.TRADEABILITY,
        ScoreDimension.LIQUIDITY,
        ScoreDimension.EVENT_RISK,
        ScoreDimension.CORPORATE_INSIDER,
        ScoreDimension.CONGRESSIONAL,
        ScoreDimension.DATA_QUALITY,
    ),
) -> Scorecard:
    actual_instrument = instrument or _instrument()
    scale = ScoreScale(name="raw", minimum=Decimal("-1"), maximum=Decimal("1"))
    scores = tuple(
        DimensionScore(
            dimension=dimension,
            value=Decimal("0.4"),
            scale=scale,
            methodology_version=_version("score-v2"),
            evidence_spans=(evidence_span or _evidence_span(),),
        )
        for dimension in dimensions
    )
    return Scorecard(
        instrument=actual_instrument,
        horizon=horizon,
        evaluated_at=evaluated_at or _timestamp(11),
        feature_version=_version("features-v2"),
        model_version=_version("model-v1"),
        scores=scores,
    )


def _recommendation(
    *,
    action: RecommendationAction = RecommendationAction.LONG,
    abstention_reason: AbstentionReason | None = None,
    instrument: InstrumentRef | None = None,
    horizon: TradingHorizon = TradingHorizon.SWING,
    scorecard: Scorecard | None = None,
) -> Recommendation:
    actual_instrument = instrument or _instrument()
    score_evidence = _evidence_span()
    supporting_evidence = () if action in _ABSTAINING_ACTIONS else (score_evidence,)
    counter_evidence = (_evidence_span("counter-1"),)
    timed_evidence = supporting_evidence + counter_evidence
    if score_evidence not in timed_evidence:
        timed_evidence += (score_evidence,)
    return Recommendation(
        id=RecommendationId(value="recommendation-1"),
        instrument=actual_instrument,
        action=action,
        horizon=horizon,
        decision_horizon=(
            DecisionHorizon.INTRADAY_REACTION
            if horizon is TradingHorizon.DAY_TRADE
            else DecisionHorizon.MULTI_SESSION_SWING
        ),
        strategy=_strategy(),
        decision_at=_timestamp(12),
        evidence_context=_evidence_context(*timed_evidence),
        validity=ValidityWindow(_timestamp(12), _timestamp(15)),
        data_snapshot=_data_snapshot(),
        scorecard=scorecard
        or _scorecard(instrument=actual_instrument, horizon=horizon, evidence_span=score_evidence),
        cost_assumption_version=_version("costs-v2"),
        rationale="Evidence supports the research decision.",
        supporting_evidence=supporting_evidence,
        counter_evidence=counter_evidence,
        missing_information=("Future catalyst timing",),
        quality_warnings=("Limited history",),
        abstention_reason=abstention_reason,
    )


_ABSTAINING_ACTIONS: frozenset[RecommendationAction] = frozenset(
    {
        RecommendationAction.WAIT,
        RecommendationAction.NO_TRADE,
    }
)


def _attempt_mutation(instance: object, attribute: str, value: object) -> None:
    setattr(instance, attribute, value)


def test_recommendation_actions_are_exact_and_sell_is_absent() -> None:
    assert {action.value for action in RecommendationAction} == {
        "LONG",
        "SHORT_CANDIDATE",
        "HOLD",
        "REDUCE",
        "EXIT",
        "WAIT",
        "NO_TRADE",
    }
    assert not hasattr(RecommendationAction, "SELL")

    with pytest.raises(ValueError):
        RecommendationAction("SELL")


@pytest.mark.parametrize("action", (RecommendationAction.NO_TRADE, RecommendationAction.WAIT))
def test_wait_and_no_trade_require_an_explicit_abstention_reason(
    action: RecommendationAction,
) -> None:
    with pytest.raises(ValueError, match="require an abstention reason"):
        _recommendation(action=action)

    recommendation = _recommendation(
        action=action,
        abstention_reason=AbstentionReason.MISSING_CRITICAL_DATA,
    )
    assert recommendation.abstention_reason is AbstentionReason.MISSING_CRITICAL_DATA


def test_non_abstaining_recommendation_requires_evidence_and_rejects_abstention_reason() -> None:
    with pytest.raises(ValueError, match="only WAIT and NO_TRADE"):
        _recommendation(
            action=RecommendationAction.LONG,
            abstention_reason=AbstentionReason.OTHER,
        )

    with pytest.raises(
        ValueError,
        match="require every independent mandatory score dimension; missing: tradeability, liquidity",
    ):
        _recommendation(scorecard=_scorecard(dimensions=(ScoreDimension.DIRECTION,)))

    recommendation = _recommendation()
    with pytest.raises(ValueError, match="supporting evidence"):
        Recommendation(
            id=recommendation.id,
            instrument=recommendation.instrument,
            action=recommendation.action,
            horizon=recommendation.horizon,
            decision_horizon=recommendation.decision_horizon,
            strategy=recommendation.strategy,
            decision_at=recommendation.decision_at,
            evidence_context=recommendation.evidence_context,
            validity=recommendation.validity,
            data_snapshot=recommendation.data_snapshot,
            scorecard=recommendation.scorecard,
            cost_assumption_version=recommendation.cost_assumption_version,
            rationale=recommendation.rationale,
        )


@pytest.mark.parametrize(
    "missing_dimension",
    (
        ScoreDimension.DIRECTION,
        ScoreDimension.TRADEABILITY,
        ScoreDimension.LIQUIDITY,
        ScoreDimension.EVENT_RISK,
        ScoreDimension.CORPORATE_INSIDER,
        ScoreDimension.CONGRESSIONAL,
        ScoreDimension.DATA_QUALITY,
    ),
)
def test_non_abstaining_recommendation_requires_each_mandatory_dimension(
    missing_dimension: ScoreDimension,
) -> None:
    dimensions = tuple(
        dimension for dimension in ScoreDimension if dimension is not missing_dimension
    )

    with pytest.raises(ValueError) as error:
        _recommendation(scorecard=_scorecard(dimensions=dimensions))

    assert str(error.value).endswith(f"missing: {missing_dimension.value}")


def test_recommendation_preserves_evidence_uncertainty_and_versions() -> None:
    recommendation = _recommendation(action=RecommendationAction.SHORT_CANDIDATE)

    assert recommendation.strategy.version == _version("strategy-v2")
    assert recommendation.data_snapshot.data_version == _version("data-v4")
    assert recommendation.scorecard.feature_version == _version("features-v2")
    assert recommendation.scorecard.model_version == _version("model-v1")
    assert recommendation.cost_assumption_version == _version("costs-v2")
    assert recommendation.supporting_evidence == (_evidence_span(),)
    assert recommendation.counter_evidence == (_evidence_span("counter-1"),)
    assert recommendation.missing_information == ("Future catalyst timing",)
    assert recommendation.quality_warnings == ("Limited history",)
    assert not hasattr(recommendation, "submit")
    assert not hasattr(recommendation, "approve")


def test_recommendation_rejects_mismatched_or_future_scorecard() -> None:
    other_instrument = _instrument("instrument-2")
    with pytest.raises(ValueError, match="instrument"):
        _recommendation(scorecard=_scorecard(instrument=other_instrument))

    with pytest.raises(ValueError, match="horizon"):
        _recommendation(scorecard=_scorecard(horizon=TradingHorizon.DAY_TRADE))

    with pytest.raises(ValueError, match="after"):
        _recommendation(scorecard=_scorecard(evaluated_at=_timestamp(13)))


def test_recommendation_rejects_quarantined_supporting_and_counter_artifacts() -> None:
    recommendation = _recommendation()
    supporting_evidence = recommendation.supporting_evidence[0]
    quarantined_supporting_document = replace(
        supporting_evidence.document,
        artifact=replace(
            supporting_evidence.document.artifact,
            quality=QualityAssessment(
                QualityStatus.QUARANTINED,
                (QualityFinding("synthetic-quarantine", QualitySeverity.ERROR, "Synthetic."),),
            ),
        ),
    )
    with pytest.raises(
        ValueError, match="recommendation evidence artifacts must all have accepted quality"
    ):
        replace(
            recommendation,
            supporting_evidence=(
                replace(supporting_evidence, document=quarantined_supporting_document),
            ),
        )

    counter_evidence = recommendation.counter_evidence[0]
    quarantined_counter_document = replace(
        counter_evidence.document,
        artifact=replace(
            counter_evidence.document.artifact,
            quality=QualityAssessment(
                QualityStatus.QUARANTINED,
                (QualityFinding("synthetic-quarantine", QualitySeverity.ERROR, "Synthetic."),),
            ),
        ),
    )
    with pytest.raises(
        ValueError, match="recommendation evidence artifacts must all have accepted quality"
    ):
        replace(
            recommendation,
            counter_evidence=(replace(counter_evidence, document=quarantined_counter_document),),
        )


def test_recommendation_is_frozen_slotted_and_hashable() -> None:
    recommendation = _recommendation()

    assert hash(recommendation) == hash(_recommendation())
    assert not hasattr(recommendation, "__dict__")
    with pytest.raises(FrozenInstanceError):
        _attempt_mutation(recommendation, "action", RecommendationAction.EXIT)


def test_recommendation_timing_requires_complete_compatible_nonexpired_context() -> None:
    recommendation = _recommendation()

    assert recommendation.is_valid_at(_timestamp(14))
    assert not recommendation.is_valid_at(_timestamp(15))
    with pytest.raises(ValueError, match="compatible"):
        replace(
            recommendation,
            decision_horizon=DecisionHorizon.INTRADAY_REACTION,
        )
    with pytest.raises(ValueError, match="knowledge cutoffs"):
        RecommendationEvidenceContext(
            _timestamp(12),
            KnowledgeCutoffs(
                _timestamp(13),
                _timestamp(13),
                _timestamp(13),
                _timestamp(13),
                _timestamp(13),
            ),
            _evidence_context(_evidence_span()).evidence_timings,
        )
    with pytest.raises(ValueError, match="timezone-aware"):
        UtcTimestamp(datetime(2026, 8, 5, 12))


def test_recommendation_requires_decision_time_validity_snapshot_and_all_evidence_timing() -> None:
    recommendation = _recommendation()
    with pytest.raises(ValueError, match="start at decision_at"):
        replace(
            recommendation,
            validity=ValidityWindow(_timestamp(11), _timestamp(15)),
        )
    with pytest.raises(ValueError, match="data_snapshot cannot be created after"):
        replace(
            recommendation,
            data_snapshot=DataSnapshotRef(
                snapshot_id=recommendation.data_snapshot.snapshot_id,
                data_version=recommendation.data_snapshot.data_version,
                created_at=_timestamp(13),
            ),
        )

    uncovered_score_evidence = _evidence_span("scorecard-uncovered")
    score = recommendation.scorecard.scores[0]
    with pytest.raises(ValueError, match="five-cutoff timing"):
        replace(
            recommendation,
            scorecard=replace(
                recommendation.scorecard,
                scores=(
                    replace(score, evidence_spans=(uncovered_score_evidence,)),
                    *recommendation.scorecard.scores[1:],
                ),
            ),
        )

    with pytest.raises(ValueError, match="five-cutoff timing"):
        replace(recommendation, supporting_evidence=(uncovered_score_evidence,))


def test_recommendation_rejects_scorecard_evidence_not_visible_at_evaluation() -> None:
    recommendation = _recommendation()
    scorecard_span = recommendation.scorecard.scores[0].evidence_spans[0]
    late_timing = EvidenceTiming(
        scorecard_span,
        KnowledgeTimeline(
            Availability(_timestamp(12), TimestampQuality.KNOWN, _timestamp(12)),
            _timestamp(12),
            _timestamp(12),
        ),
        RevisionMetadata(
            RevisionKind.ORIGINAL,
            _version("late-scorecard-evidence-v1"),
            None,
            _timestamp(12),
        ),
    )
    decision_visible_context = replace(
        recommendation.evidence_context,
        evidence_timings=tuple(
            late_timing if timing.span == scorecard_span else timing
            for timing in recommendation.evidence_context.evidence_timings
        ),
    )

    with pytest.raises(ValueError, match="scorecard evaluated_at"):
        replace(recommendation, evidence_context=decision_visible_context)
