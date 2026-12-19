"""Explainable research recommendations and explicit abstention."""

from dataclasses import dataclass
from enum import StrEnum

from ai_trading_lab.domain.data import KnowledgeCutoffs, QualityStatus
from ai_trading_lab.domain.experiments import DataSnapshotRef
from ai_trading_lab.domain.identifiers import RecommendationId, VersionRef
from ai_trading_lab.domain.instruments import InstrumentRef
from ai_trading_lab.domain.scoring import Scorecard, ScoreDimension
from ai_trading_lab.domain.strategies import StrategyRef, TradingHorizon
from ai_trading_lab.domain.temporal import UtcTimestamp
from ai_trading_lab.domain.timing import (
    DecisionHorizon,
    EvidenceSpan,
    RecommendationEvidenceContext,
    ValidityWindow,
    horizon_is_compatible,
)


class RecommendationAction(StrEnum):
    """Unambiguous recommendation actions; ``SELL`` is intentionally absent."""

    LONG = "LONG"
    SHORT_CANDIDATE = "SHORT_CANDIDATE"
    HOLD = "HOLD"
    REDUCE = "REDUCE"
    EXIT = "EXIT"
    WAIT = "WAIT"
    NO_TRADE = "NO_TRADE"


class AbstentionReason(StrEnum):
    """Reasons a recommendation deliberately declines to propose action."""

    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    MISSING_CRITICAL_DATA = "missing_critical_data"
    STALE_DATA = "stale_data"
    LOW_DATA_QUALITY = "low_data_quality"
    CONFLICTING_EVIDENCE = "conflicting_evidence"
    MODEL_DISAGREEMENT = "model_disagreement"
    OUTSIDE_STRATEGY = "outside_strategy"
    UNRESOLVED_REACTION = "unresolved_reaction"
    INACTIONABLE_MARKET = "inactionable_market"
    EXPIRED = "expired"
    INCOMPATIBLE_HORIZON = "incompatible_horizon"
    OTHER = "other"


_ABSTAINING_ACTIONS = frozenset(
    {
        RecommendationAction.WAIT,
        RecommendationAction.NO_TRADE,
    }
)


# This is a recommendation-bound safety gate, not a generic Scorecard invariant.
# Earlier domain consumers may legitimately retain a partial scorecard while they are
# collecting evidence, but a non-abstaining M5 recommendation must expose every
# independently reviewable decision dimension.
REQUIRED_RECOMMENDATION_SCORE_DIMENSIONS: tuple[ScoreDimension, ...] = (
    ScoreDimension.DIRECTION,
    ScoreDimension.TRADEABILITY,
    ScoreDimension.LIQUIDITY,
    ScoreDimension.EVENT_RISK,
    ScoreDimension.CORPORATE_INSIDER,
    ScoreDimension.CONGRESSIONAL,
    ScoreDimension.DATA_QUALITY,
)


def _normalize_required_text(value: str, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a string")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_name} must not be blank")
    return normalized


def _validate_evidence_tuple(value: tuple[EvidenceSpan, ...], field_name: str) -> None:
    if not isinstance(value, tuple):
        raise TypeError(f"{field_name} must be a tuple")
    if not all(isinstance(span, EvidenceSpan) for span in value):
        raise TypeError(f"{field_name} must contain only EvidenceSpan values")
    if len(value) != len(set(value)):
        raise ValueError(f"{field_name} must not repeat an exact immutable source span")


def _normalize_text_tuple(value: tuple[str, ...], field_name: str) -> tuple[str, ...]:
    if not isinstance(value, tuple):
        raise TypeError(f"{field_name} must be a tuple")
    return tuple(_normalize_required_text(item, field_name) for item in value)


def _scorecard_evidence_is_visible_at_evaluation(
    context: RecommendationEvidenceContext,
    spans: tuple[EvidenceSpan, ...],
    evaluated_at: UtcTimestamp,
) -> bool:
    """Keep scoring from using evidence that was only visible at the later decision time."""
    evaluation_cutoffs = KnowledgeCutoffs(
        evaluated_at,
        evaluated_at,
        evaluated_at,
        evaluated_at,
        evaluated_at,
    )
    timings = {timing.evidence: timing for timing in context.evidence_timings}
    return all(
        (timing := timings.get(span.evidence)) is not None
        and timing.span == span
        and timing.is_visible_at(evaluation_cutoffs)
        for span in spans
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class Recommendation:
    """A versioned research decision that cannot authorize execution."""

    id: RecommendationId
    instrument: InstrumentRef
    action: RecommendationAction
    horizon: TradingHorizon
    decision_horizon: DecisionHorizon
    strategy: StrategyRef
    decision_at: UtcTimestamp
    evidence_context: RecommendationEvidenceContext
    validity: ValidityWindow
    data_snapshot: DataSnapshotRef
    scorecard: Scorecard
    cost_assumption_version: VersionRef
    rationale: str
    supporting_evidence: tuple[EvidenceSpan, ...] = ()
    counter_evidence: tuple[EvidenceSpan, ...] = ()
    missing_information: tuple[str, ...] = ()
    quality_warnings: tuple[str, ...] = ()
    abstention_reason: AbstentionReason | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, RecommendationId):
            raise TypeError("id must be a RecommendationId")
        if not isinstance(self.instrument, InstrumentRef):
            raise TypeError("instrument must be an InstrumentRef")
        if not isinstance(self.action, RecommendationAction):
            raise TypeError("action must be a RecommendationAction")
        if not isinstance(self.horizon, TradingHorizon):
            raise TypeError("horizon must be a TradingHorizon")
        if not isinstance(self.decision_horizon, DecisionHorizon):
            raise TypeError("decision_horizon must be a DecisionHorizon")
        if not horizon_is_compatible(self.decision_horizon, self.horizon):
            raise ValueError("decision_horizon must be compatible with horizon")
        if not isinstance(self.strategy, StrategyRef):
            raise TypeError("strategy must be a StrategyRef")
        if not isinstance(self.decision_at, UtcTimestamp):
            raise TypeError("decision_at must be a UtcTimestamp")
        if not isinstance(self.evidence_context, RecommendationEvidenceContext):
            raise TypeError("evidence_context must be a RecommendationEvidenceContext")
        if not isinstance(self.validity, ValidityWindow):
            raise TypeError("validity must be a ValidityWindow")
        if self.evidence_context.as_of != self.decision_at:
            raise ValueError("evidence_context as_of must equal decision_at")
        if self.validity.valid_from != self.decision_at:
            raise ValueError("validity must start at decision_at")
        if not isinstance(self.data_snapshot, DataSnapshotRef):
            raise TypeError("data_snapshot must be a DataSnapshotRef")
        if self.data_snapshot.created_at.value > self.decision_at.value:
            raise ValueError("data_snapshot cannot be created after the recommendation decision")
        if not isinstance(self.scorecard, Scorecard):
            raise TypeError("scorecard must be a Scorecard")
        if not isinstance(self.cost_assumption_version, VersionRef):
            raise TypeError("cost_assumption_version must be a VersionRef")

        if self.scorecard.instrument != self.instrument:
            raise ValueError("scorecard instrument must match recommendation instrument")
        if self.scorecard.horizon is not self.horizon:
            raise ValueError("scorecard horizon must match recommendation horizon")
        if self.scorecard.evaluated_at.value > self.decision_at.value:
            raise ValueError("scorecard cannot be evaluated after the recommendation decision")

        missing_score_dimensions = self.missing_required_score_dimensions()
        if self.action not in _ABSTAINING_ACTIONS and missing_score_dimensions:
            missing_values = ", ".join(dimension.value for dimension in missing_score_dimensions)
            raise ValueError(
                "non-abstaining recommendations require every independent mandatory score "
                f"dimension; missing: {missing_values}"
            )

        _validate_evidence_tuple(self.supporting_evidence, "supporting_evidence")
        _validate_evidence_tuple(self.counter_evidence, "counter_evidence")
        scorecard_evidence = tuple(
            span for score in self.scorecard.scores for span in score.evidence_spans
        )
        cited_evidence = self.supporting_evidence + self.counter_evidence + scorecard_evidence
        if any(
            span.document.artifact.quality.status is not QualityStatus.ACCEPTED
            for span in cited_evidence
        ):
            raise ValueError("recommendation evidence artifacts must all have accepted quality")
        if not self.evidence_context.covers_spans(cited_evidence):
            raise ValueError("every cited evidence span requires five-cutoff timing evidence")
        if not _scorecard_evidence_is_visible_at_evaluation(
            self.evidence_context,
            scorecard_evidence,
            self.scorecard.evaluated_at,
        ):
            raise ValueError(
                "every scorecard evidence span must be visible at scorecard evaluated_at"
            )
        if self.action not in _ABSTAINING_ACTIONS and not self.supporting_evidence:
            raise ValueError("non-abstaining recommendations require supporting evidence")
        if self.action in _ABSTAINING_ACTIONS:
            if not isinstance(self.abstention_reason, AbstentionReason):
                raise ValueError("WAIT and NO_TRADE require an abstention reason")
        elif self.abstention_reason is not None:
            raise ValueError("only WAIT and NO_TRADE may carry an abstention reason")

        object.__setattr__(self, "rationale", _normalize_required_text(self.rationale, "rationale"))
        object.__setattr__(
            self,
            "missing_information",
            _normalize_text_tuple(self.missing_information, "missing_information"),
        )
        object.__setattr__(
            self,
            "quality_warnings",
            _normalize_text_tuple(self.quality_warnings, "quality_warnings"),
        )

    def is_valid_at(self, as_of: UtcTimestamp) -> bool:
        """Return whether this research recommendation remains valid at *as_of*."""
        if not isinstance(as_of, UtcTimestamp):
            raise TypeError("as_of must be a UtcTimestamp")
        return self.validity.contains(as_of)

    def missing_required_score_dimensions(self) -> tuple[ScoreDimension, ...]:
        """Return M5 decision dimensions absent from this recommendation's scorecard."""
        return tuple(
            dimension
            for dimension in REQUIRED_RECOMMENDATION_SCORE_DIMENSIONS
            if self.scorecard.score_for(dimension) is None
        )
