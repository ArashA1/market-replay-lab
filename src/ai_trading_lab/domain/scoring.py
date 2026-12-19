"""Versioned, dimension-preserving research scores."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from ai_trading_lab.domain.data import QualityStatus
from ai_trading_lab.domain.identifiers import VersionRef
from ai_trading_lab.domain.instruments import InstrumentRef
from ai_trading_lab.domain.provenance import EvidenceRef
from ai_trading_lab.domain.strategies import TradingHorizon
from ai_trading_lab.domain.temporal import UtcTimestamp
from ai_trading_lab.domain.timing import EvidenceSpan


class ScoreDimension(StrEnum):
    """Independent research dimensions that must not be hidden by a composite."""

    DIRECTION = "direction"
    TRADEABILITY = "tradeability"
    LIQUIDITY = "liquidity"
    EVENT_RISK = "event_risk"
    OPTIONS_QUALITY = "options_quality"
    DATA_QUALITY = "data_quality"
    CORPORATE_INSIDER = "corporate_insider"
    CONGRESSIONAL = "congressional"
    RESEARCH_STRENGTH = "research_strength"


def _require_decimal(value: Decimal, field_name: str) -> None:
    if not isinstance(value, Decimal):
        raise TypeError(f"{field_name} must be a Decimal")
    if not value.is_finite():
        raise ValueError(f"{field_name} must be finite")


def _normalize_optional_text(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a string or None")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_name} must not be blank")
    return normalized


@dataclass(frozen=True, slots=True, kw_only=True)
class ScoreScale:
    """Named bounds for a raw score; bounds do not imply probability calibration."""

    name: str
    minimum: Decimal
    maximum: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.name, str):
            raise TypeError("name must be a string")
        normalized_name = self.name.strip()
        if not normalized_name:
            raise ValueError("name must not be blank")
        _require_decimal(self.minimum, "minimum")
        _require_decimal(self.maximum, "maximum")
        if self.minimum >= self.maximum:
            raise ValueError("minimum must be less than maximum")
        object.__setattr__(self, "name", normalized_name)

    def contains(self, value: Decimal) -> bool:
        """Return whether *value* is finite and lies within the inclusive bounds."""

        _require_decimal(value, "value")
        return self.minimum <= value <= self.maximum


@dataclass(frozen=True, slots=True, kw_only=True)
class DimensionScore:
    """A raw, methodology-versioned score bound to immutable exact source spans."""

    dimension: ScoreDimension
    value: Decimal
    scale: ScoreScale
    methodology_version: VersionRef
    evidence_spans: tuple[EvidenceSpan, ...] = ()
    uncertainty: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.dimension, ScoreDimension):
            raise TypeError("dimension must be a ScoreDimension")
        if not isinstance(self.scale, ScoreScale):
            raise TypeError("scale must be a ScoreScale")
        if not isinstance(self.methodology_version, VersionRef):
            raise TypeError("methodology_version must be a VersionRef")
        _require_decimal(self.value, "value")
        if not self.scale.contains(self.value):
            raise ValueError("value must fall within scale bounds")
        if not isinstance(self.evidence_spans, tuple):
            raise TypeError("evidence_spans must be a tuple")
        if not self.evidence_spans:
            raise ValueError("evidence_spans must contain at least one exact immutable source span")
        if not all(isinstance(span, EvidenceSpan) for span in self.evidence_spans):
            raise TypeError("evidence_spans must contain only EvidenceSpan values")
        if len(self.evidence_spans) != len(set(self.evidence_spans)):
            raise ValueError("evidence_spans must not repeat an exact immutable source span")
        if any(
            span.document.artifact.quality.status is not QualityStatus.ACCEPTED
            for span in self.evidence_spans
        ):
            raise ValueError("score evidence artifacts must all have accepted quality")
        object.__setattr__(
            self,
            "uncertainty",
            _normalize_optional_text(self.uncertainty, "uncertainty"),
        )

    @property
    def evidence_refs(self) -> tuple[EvidenceRef, ...]:
        """Expose references only as a derived display convenience, never as score evidence."""
        return tuple(span.evidence for span in self.evidence_spans)


@dataclass(frozen=True, slots=True, kw_only=True)
class Scorecard:
    """Scores for one instrument and horizon without an authoritative composite."""

    instrument: InstrumentRef
    horizon: TradingHorizon
    evaluated_at: UtcTimestamp
    feature_version: VersionRef
    scores: tuple[DimensionScore, ...]
    model_version: VersionRef | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.instrument, InstrumentRef):
            raise TypeError("instrument must be an InstrumentRef")
        if not isinstance(self.horizon, TradingHorizon):
            raise TypeError("horizon must be a TradingHorizon")
        if not isinstance(self.evaluated_at, UtcTimestamp):
            raise TypeError("evaluated_at must be a UtcTimestamp")
        if not isinstance(self.feature_version, VersionRef):
            raise TypeError("feature_version must be a VersionRef")
        if self.model_version is not None and not isinstance(self.model_version, VersionRef):
            raise TypeError("model_version must be a VersionRef or None")
        if not isinstance(self.scores, tuple):
            raise TypeError("scores must be a tuple")
        if not self.scores:
            raise ValueError("scores must contain at least one dimension")
        if not all(isinstance(score, DimensionScore) for score in self.scores):
            raise TypeError("scores must contain only DimensionScore values")
        dimensions = tuple(score.dimension for score in self.scores)
        if len(set(dimensions)) != len(dimensions):
            raise ValueError("scores must not contain duplicate dimensions")

    def score_for(self, dimension: ScoreDimension) -> DimensionScore | None:
        """Return the score for *dimension* without constructing a composite."""

        if not isinstance(dimension, ScoreDimension):
            raise TypeError("dimension must be a ScoreDimension")
        return next((score for score in self.scores if score.dimension is dimension), None)
