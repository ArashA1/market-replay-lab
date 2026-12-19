"""Versioned deterministic cross-candidate ranking without a profit-probability composite."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from ai_trading_lab.domain.data import QualityStatus
from ai_trading_lab.domain.earnings import (
    ActionabilityAssessment,
    EarningsReactionState,
    ReactionAssessment,
)
from ai_trading_lab.domain.identifiers import RankingPolicyId, ResearchCandidateId, VersionRef
from ai_trading_lab.domain.recommendations import Recommendation, RecommendationAction
from ai_trading_lab.domain.scoring import DimensionScore, ScoreDimension
from ai_trading_lab.domain.temporal import UtcTimestamp


class DimensionOrder(StrEnum):
    """Explicit ordering for one retained raw research-score dimension."""

    HIGHER_FIRST = "higher_first"
    LOWER_FIRST = "lower_first"


@dataclass(frozen=True, slots=True)
class RankingDimensionRule:
    """One ordered-dimension rule; its raw component remains visible in every result."""

    dimension: ScoreDimension
    order: DimensionOrder

    def __post_init__(self) -> None:
        if not isinstance(self.dimension, ScoreDimension):
            raise TypeError("dimension must be a ScoreDimension")
        if not isinstance(self.order, DimensionOrder):
            raise TypeError("order must be a DimensionOrder")


@dataclass(frozen=True, slots=True)
class CandidateRankingPolicy:
    """A named immutable sequence of raw-score ordering rules, not a weighted composite."""

    policy_id: RankingPolicyId
    version: VersionRef
    ordered_dimensions: tuple[RankingDimensionRule, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.policy_id, RankingPolicyId):
            raise TypeError("policy_id must be a RankingPolicyId")
        if not isinstance(self.version, VersionRef):
            raise TypeError("version must be a VersionRef")
        if not isinstance(self.ordered_dimensions, tuple) or not self.ordered_dimensions:
            raise ValueError("ordered_dimensions must be a non-empty tuple")
        if not all(isinstance(rule, RankingDimensionRule) for rule in self.ordered_dimensions):
            raise TypeError("ordered_dimensions must contain only RankingDimensionRule values")
        dimensions = tuple(rule.dimension for rule in self.ordered_dimensions)
        if len(dimensions) != len(set(dimensions)):
            raise ValueError("ordered_dimensions must not repeat a score dimension")


@dataclass(frozen=True, slots=True)
class ResearchCandidate:
    """A later-consumer input joining a recommendation with its reaction and feasibility outcome."""

    candidate_id: ResearchCandidateId
    recommendation: Recommendation
    reaction: ReactionAssessment
    actionability: ActionabilityAssessment

    def __post_init__(self) -> None:
        if not isinstance(self.candidate_id, ResearchCandidateId):
            raise TypeError("candidate_id must be a ResearchCandidateId")
        if not isinstance(self.recommendation, Recommendation):
            raise TypeError("recommendation must be a Recommendation")
        if not isinstance(self.reaction, ReactionAssessment):
            raise TypeError("reaction must be a ReactionAssessment")
        if not isinstance(self.actionability, ActionabilityAssessment):
            raise TypeError("actionability must be an ActionabilityAssessment")

    @property
    def reaction_state(self) -> EarningsReactionState:
        """Expose the retained reaction state without separating it from its evidence."""
        return self.reaction.state


@dataclass(frozen=True, slots=True)
class RankedCandidate:
    """A candidate plus its complete retained raw components and inclusion/exclusion evidence."""

    candidate: ResearchCandidate
    policy: CandidateRankingPolicy
    as_of: UtcTimestamp
    score_components: tuple[DimensionScore, ...]
    included: bool
    rank: int | None
    exclusion_reason: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.candidate, ResearchCandidate):
            raise TypeError("candidate must be a ResearchCandidate")
        if not isinstance(self.policy, CandidateRankingPolicy):
            raise TypeError("policy must be a CandidateRankingPolicy")
        if not isinstance(self.as_of, UtcTimestamp):
            raise TypeError("as_of must be a UtcTimestamp")
        if not isinstance(self.score_components, tuple):
            raise TypeError("score_components must be a tuple")
        if not all(isinstance(item, DimensionScore) for item in self.score_components):
            raise TypeError("score_components must contain only DimensionScore values")
        if self.score_components != _components_for(self.candidate):
            raise ValueError("score_components must retain the candidate's complete raw scorecard")
        if not isinstance(self.included, bool):
            raise TypeError("included must be a bool")
        expected_exclusion = _exclusion_reason(self.candidate, self.as_of, self.policy)
        if self.included:
            if not isinstance(self.rank, int) or isinstance(self.rank, bool) or self.rank < 1:
                raise ValueError("an included candidate requires a positive integer rank")
            if self.exclusion_reason is not None:
                raise ValueError("an included candidate must not carry an exclusion reason")
            if expected_exclusion is not None:
                raise ValueError(
                    "an included candidate must be eligible under its policy and as_of"
                )
        else:
            if self.rank is not None:
                raise ValueError("an excluded candidate must not have a rank")
            if not isinstance(self.exclusion_reason, str) or not self.exclusion_reason.strip():
                raise ValueError("an excluded candidate requires an exclusion reason")
            object.__setattr__(self, "exclusion_reason", self.exclusion_reason.strip())
            if expected_exclusion is None:
                raise ValueError("an excluded candidate must have a policy-derived exclusion")
            if self.exclusion_reason != expected_exclusion:
                raise ValueError("an excluded candidate must retain its policy-derived exclusion")


@dataclass(frozen=True, slots=True)
class RankedCandidateSet:
    """Complete deterministic output for a policy: eligible ordering and every exclusion reason."""

    policy: CandidateRankingPolicy
    as_of: UtcTimestamp
    included: tuple[RankedCandidate, ...]
    excluded: tuple[RankedCandidate, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.policy, CandidateRankingPolicy):
            raise TypeError("policy must be a CandidateRankingPolicy")
        if not isinstance(self.as_of, UtcTimestamp):
            raise TypeError("as_of must be a UtcTimestamp")
        for value, field, expected_state in (
            (self.included, "included", True),
            (self.excluded, "excluded", False),
        ):
            if not isinstance(value, tuple):
                raise TypeError(f"{field} must be a tuple")
            if not all(isinstance(item, RankedCandidate) for item in value):
                raise TypeError(f"{field} must contain only RankedCandidate values")
            if any(item.included is not expected_state for item in value):
                raise ValueError(f"{field} contains a candidate with the wrong inclusion state")
            if any(item.policy != self.policy or item.as_of != self.as_of for item in value):
                raise ValueError(f"{field} candidates must use this set's exact policy and as_of")
        ranks = tuple(item.rank for item in self.included)
        if ranks != tuple(range(1, len(self.included) + 1)):
            raise ValueError("included candidates must have consecutive ranks")
        expected_included = tuple(
            sorted(
                self.included,
                key=lambda item: _candidate_sort_key(item.candidate, self.policy),
            )
        )
        if self.included != expected_included:
            raise ValueError(
                "included candidates must be in exact policy lexicographic order and identity tie order"
            )
        ids = tuple(item.candidate.candidate_id for item in (*self.included, *self.excluded))
        if len(ids) != len(set(ids)):
            raise ValueError("a candidate set must not repeat a candidate identity")


def _components_for(candidate: ResearchCandidate) -> tuple[DimensionScore, ...]:
    return candidate.recommendation.scorecard.scores


def _missing_policy_score_dimensions(
    candidate: ResearchCandidate, policy: CandidateRankingPolicy
) -> tuple[ScoreDimension, ...]:
    scorecard = candidate.recommendation.scorecard
    return tuple(
        rule.dimension
        for rule in policy.ordered_dimensions
        if scorecard.score_for(rule.dimension) is None
    )


def _candidate_sort_key(
    candidate: ResearchCandidate, policy: CandidateRankingPolicy
) -> tuple[object, ...]:
    """Return the policy's full lexicographic key, with stable identity as the final tie-breaker."""
    by_dimension = {component.dimension: component for component in _components_for(candidate)}
    values: list[object] = []
    for rule in policy.ordered_dimensions:
        component = by_dimension[rule.dimension]
        values.append(
            -component.value if rule.order is DimensionOrder.HIGHER_FIRST else component.value
        )
    values.append(candidate.candidate_id.value)
    return tuple(values)


def _context_evidence_exclusion_reason(candidate: ResearchCandidate) -> str | None:
    """Require reaction and actionability proof in the recommendation's exact decision context."""
    recommendation = candidate.recommendation
    retained_spans = (
        *candidate.reaction.evidence,
        *candidate.actionability.evidence,
        *recommendation.supporting_evidence,
        *recommendation.counter_evidence,
        *(span for score in recommendation.scorecard.scores for span in score.evidence_spans),
    )
    if any(
        span.document.artifact.quality.status is not QualityStatus.ACCEPTED
        for span in retained_spans
    ):
        return "evidence_artifact_quality_not_accepted"
    if not recommendation.evidence_context.covers_spans(candidate.reaction.evidence):
        return "reaction_evidence_not_bound_to_recommendation_context"
    if candidate.actionability.evidence_context != recommendation.evidence_context:
        return "actionability_evidence_context_mismatch"
    if not recommendation.evidence_context.covers_spans(candidate.actionability.evidence):
        return "actionability_evidence_not_bound_to_recommendation_context"
    if candidate.actionability.inputs.reaction != candidate.reaction:
        return "actionability_reaction_proof_mismatch"
    cited_evidence = {
        *recommendation.supporting_evidence,
        *recommendation.counter_evidence,
        *(span for score in recommendation.scorecard.scores for span in score.evidence_spans),
    }
    if not set(candidate.reaction.evidence) <= cited_evidence:
        return "reaction_evidence_not_cited_by_recommendation"
    if not set(candidate.actionability.evidence) <= cited_evidence:
        return "actionability_evidence_not_cited_by_recommendation"
    return None


def _exclusion_reason(
    candidate: ResearchCandidate, as_of: UtcTimestamp, policy: CandidateRankingPolicy
) -> str | None:
    recommendation = candidate.recommendation
    if as_of.value < recommendation.decision_at.value:
        return "recommendation_before_decision"
    if recommendation.action in {RecommendationAction.WAIT, RecommendationAction.NO_TRADE}:
        return "recommendation_abstains"
    if not recommendation.is_valid_at(as_of):
        return "recommendation_expired"
    context_reason = _context_evidence_exclusion_reason(candidate)
    if context_reason is not None:
        return context_reason
    if candidate.reaction_state is not EarningsReactionState.CONFIRMED:
        return "reaction_not_confirmed"
    if candidate.actionability.action in {RecommendationAction.WAIT, RecommendationAction.NO_TRADE}:
        return "actionability_abstains"
    if candidate.actionability.action is not recommendation.action:
        return "actionability_action_mismatch"
    missing_score_dimensions = recommendation.missing_required_score_dimensions()
    if missing_score_dimensions:
        return "required_score_dimensions_missing:" + ",".join(
            dimension.value for dimension in missing_score_dimensions
        )
    missing_policy_dimensions = _missing_policy_score_dimensions(candidate, policy)
    if missing_policy_dimensions:
        return "policy_score_dimensions_missing:" + ",".join(
            dimension.value for dimension in missing_policy_dimensions
        )
    return None


def rank_candidates(
    candidates: tuple[ResearchCandidate, ...],
    policy: CandidateRankingPolicy,
    as_of: UtcTimestamp,
) -> RankedCandidateSet:
    """Rank only eligible candidates lexicographically by explicit raw dimensions then identity."""
    if not isinstance(candidates, tuple):
        raise TypeError("candidates must be a tuple")
    if not all(isinstance(candidate, ResearchCandidate) for candidate in candidates):
        raise TypeError("candidates must contain only ResearchCandidate values")
    if not isinstance(policy, CandidateRankingPolicy):
        raise TypeError("policy must be a CandidateRankingPolicy")
    if not isinstance(as_of, UtcTimestamp):
        raise TypeError("as_of must be a UtcTimestamp")
    ids = tuple(candidate.candidate_id for candidate in candidates)
    if len(ids) != len(set(ids)):
        raise ValueError("candidates must not repeat a stable candidate identity")
    eligible: list[tuple[ResearchCandidate, tuple[DimensionScore, ...]]] = []
    excluded: list[RankedCandidate] = []
    for candidate in candidates:
        components = _components_for(candidate)
        reason = _exclusion_reason(candidate, as_of, policy)
        if reason is not None:
            excluded.append(
                RankedCandidate(candidate, policy, as_of, components, False, None, reason)
            )
        else:
            eligible.append((candidate, components))

    eligible.sort(key=lambda item: _candidate_sort_key(item[0], policy))
    included = tuple(
        RankedCandidate(candidate, policy, as_of, components, True, index)
        for index, (candidate, components) in enumerate(eligible, start=1)
    )
    excluded.sort(key=lambda item: item.candidate.candidate_id.value)
    return RankedCandidateSet(policy, as_of, included, tuple(excluded))
