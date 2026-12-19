"""Tests for versioned, independent research scores."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

import pytest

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
    InstrumentId,
    ProvenanceId,
    PublicDocumentId,
    RawArtifactId,
    VersionRef,
)
from ai_trading_lab.domain.instruments import AssetClass, InstrumentRef
from ai_trading_lab.domain.public_signals import (
    AcquisitionMetadata,
    PublicDocumentEnvelope,
    PublicSourcePolicy,
    public_source_policy_definition,
)
from ai_trading_lab.domain.scoring import (
    DimensionScore,
    Scorecard,
    ScoreDimension,
    ScoreScale,
)
from ai_trading_lab.domain.strategies import TradingHorizon
from ai_trading_lab.domain.temporal import TimestampQuality, UtcTimestamp
from ai_trading_lab.domain.timing import EvidenceSpan


def _version(value: str = "v1") -> VersionRef:
    return VersionRef(value=value)


def _instrument(value: str = "instrument-1") -> InstrumentRef:
    return InstrumentRef(
        instrument_id=InstrumentId(value=value),
        asset_class=AssetClass.EQUITY,
    )


def _evidence(value: str = "evidence-1") -> EvidenceSpan:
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
        evidence_reference_for_span(EvidenceId(value), document),
        document,
        start,
        start + len(value.encode("utf-8")),
        value,
    )


def _timestamp(hour: int = 12) -> UtcTimestamp:
    return UtcTimestamp(value=datetime(2026, 8, 5, hour, tzinfo=UTC))


def _scale() -> ScoreScale:
    return ScoreScale(name="raw signed score", minimum=Decimal("-1"), maximum=Decimal("1"))


def _dimension_score(
    dimension: ScoreDimension = ScoreDimension.DIRECTION,
) -> DimensionScore:
    return DimensionScore(
        dimension=dimension,
        value=Decimal("0.25"),
        scale=_scale(),
        methodology_version=_version("score-method-v1"),
        evidence_spans=(_evidence(dimension.value),),
        uncertainty="Sparse evidence",
    )


def _attempt_mutation(instance: object, attribute: str, value: object) -> None:
    setattr(instance, attribute, value)


def test_score_dimensions_are_complete_and_independent() -> None:
    assert {dimension.value for dimension in ScoreDimension} == {
        "direction",
        "tradeability",
        "liquidity",
        "event_risk",
        "options_quality",
        "data_quality",
        "corporate_insider",
        "congressional",
        "research_strength",
    }

    with pytest.raises(ValueError):
        ScoreDimension("unknown")


def test_score_scale_requires_finite_decimal_ordered_bounds() -> None:
    scale = _scale()

    assert scale.name == "raw signed score"
    assert scale.contains(Decimal("-1"))
    assert scale.contains(Decimal("1"))
    assert not scale.contains(Decimal("1.01"))

    with pytest.raises(TypeError, match="Decimal"):
        ScoreScale(
            name="bad",
            minimum=cast(Decimal, -1.0),
            maximum=Decimal("1"),
        )
    with pytest.raises(ValueError, match="finite"):
        ScoreScale(name="bad", minimum=Decimal("NaN"), maximum=Decimal("1"))
    with pytest.raises(ValueError, match="less than"):
        ScoreScale(name="bad", minimum=Decimal("1"), maximum=Decimal("1"))


def test_dimension_score_enforces_bounds_version_and_typed_evidence() -> None:
    score = _dimension_score()

    assert score.value == Decimal("0.25")
    assert score.methodology_version == _version("score-method-v1")
    assert score.evidence_spans == (_evidence("direction"),)
    assert score.uncertainty == "Sparse evidence"

    with pytest.raises(ValueError, match="scale bounds"):
        DimensionScore(
            dimension=ScoreDimension.DIRECTION,
            value=Decimal("2"),
            scale=_scale(),
            methodology_version=_version(),
        )
    with pytest.raises(ValueError, match="at least one exact immutable source span"):
        DimensionScore(
            dimension=ScoreDimension.DIRECTION,
            value=Decimal("0"),
            scale=_scale(),
            methodology_version=_version(),
        )
    with pytest.raises(TypeError, match="tuple"):
        DimensionScore(
            dimension=ScoreDimension.DIRECTION,
            value=Decimal("0"),
            scale=_scale(),
            methodology_version=_version(),
            evidence_spans=cast(tuple[EvidenceSpan, ...], [_evidence()]),
        )
    with pytest.raises(ValueError, match="uncertainty"):
        DimensionScore(
            dimension=ScoreDimension.DIRECTION,
            value=Decimal("0"),
            scale=_scale(),
            methodology_version=_version(),
            evidence_spans=(_evidence(),),
            uncertainty=" ",
        )

    evidence = _evidence("quarantined-score")
    quarantined_document = replace(
        evidence.document,
        artifact=replace(
            evidence.document.artifact,
            quality=QualityAssessment(
                QualityStatus.QUARANTINED,
                (QualityFinding("synthetic-quarantine", QualitySeverity.ERROR, "Synthetic."),),
            ),
        ),
    )
    with pytest.raises(ValueError, match="score evidence artifacts must all have accepted quality"):
        DimensionScore(
            dimension=ScoreDimension.DIRECTION,
            value=Decimal("0"),
            scale=_scale(),
            methodology_version=_version(),
            evidence_spans=(replace(evidence, document=quarantined_document),),
        )


def test_scorecard_rejects_duplicate_dimensions_and_has_no_composite() -> None:
    direction = _dimension_score(ScoreDimension.DIRECTION)
    liquidity = _dimension_score(ScoreDimension.LIQUIDITY)
    scorecard = Scorecard(
        instrument=_instrument(),
        horizon=TradingHorizon.SWING,
        evaluated_at=_timestamp(),
        feature_version=_version("features-v3"),
        model_version=_version("model-v2"),
        scores=(direction, liquidity),
    )

    assert scorecard.score_for(ScoreDimension.DIRECTION) is direction
    assert scorecard.score_for(ScoreDimension.CONGRESSIONAL) is None
    assert not hasattr(scorecard, "composite")
    assert not hasattr(scorecard, "probability")

    with pytest.raises(ValueError, match="duplicate"):
        Scorecard(
            instrument=_instrument(),
            horizon=TradingHorizon.SWING,
            evaluated_at=_timestamp(),
            feature_version=_version(),
            scores=(direction, direction),
        )
    with pytest.raises(ValueError, match="at least one"):
        Scorecard(
            instrument=_instrument(),
            horizon=TradingHorizon.SWING,
            evaluated_at=_timestamp(),
            feature_version=_version(),
            scores=(),
        )


def test_score_objects_are_frozen_slotted_hashable_value_objects() -> None:
    score = _dimension_score()
    scorecard = Scorecard(
        instrument=_instrument(),
        horizon=TradingHorizon.DAY_TRADE,
        evaluated_at=_timestamp(),
        feature_version=_version("features-v1"),
        scores=(score,),
    )

    assert hash(score) == hash(_dimension_score())
    assert not hasattr(score, "__dict__")
    assert not hasattr(scorecard, "__dict__")
    with pytest.raises(FrozenInstanceError):
        _attempt_mutation(score, "value", Decimal("0.9"))
